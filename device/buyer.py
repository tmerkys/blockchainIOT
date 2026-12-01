"""Seller-first buyer (v3.1 G2, profile `sensor_data`): the device role buys sensor readings.

Per reading: ask the gateway for the sensor's next offer (POST /offer, t0), verify it, and
only then countersign the voucher the sensor built and POST it (POST /voucher, `t_post`).

Before signing, the buyer checks (any failure -> `BuyerRefused`, no signature, nothing sent):

* the reading's signature (`sigReading`, EIP-712 SensorReading) and the voucher's
  merchant signature both recover to the sensor address PINNED in the buyer's own .env
  (`SENSOR_ADDRESS`) -- never one taken from the response (`bad_sensor_signature`);
* readingHash = keccak256(reading text) (`reading_hash_mismatch`); towerId is the profile's
  (`wrong_tower`); the voucher is for this channel (`wrong_channel`);
* serviceRef recomputes from the fields (`serviceRef_mismatch`);
* cumulativeReadings = readings this buyer has received in the session + 1: it pays only
  for readings it actually got (`count_mismatch`, the buyer-side counterpart of the
  merchant's `meter_mismatch`);
* nonce = its next nonce (`stale_nonce`); amount = session baseline + price x count
  (`amount_mismatch`); the deadline is in the future and at most `MAX_DEADLINE_S` away
  (`bad_deadline`).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address
from hexbytes import HexBytes

from agent import AgentConfig
from voucher import Voucher, recover_sensor_reading_signer

MAX_DEADLINE_S = 600


class BuyerRefused(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, f"{code}: {reason}"


@dataclass
class Purchase:
    """One bought reading: what was sent, and the device-side marks."""

    reading: str
    body: dict[str, Any]  # the /voucher body
    t0: float  # offer requested (wall)
    t_offer: float  # offer received (wall)
    t1: float  # countersigned (wall)
    offer_ms: float  # offer round trip (monotonic)
    reading_verify_ms: float  # all checks before signing, signing excluded (monotonic)
    response: dict[str, Any] | None = None


class SensorBuyer:
    def __init__(self, *, account: Any, config: AgentConfig, sensor_address: str, clock=time.time) -> None:
        if config.profile is None or config.profile.first_signer != "seller":
            raise ValueError("SensorBuyer needs a seller-first profile (sensor_data)")
        self.account, self.config, self.profile = account, config, config.profile
        self.sensor = to_checksum_address(sensor_address)
        self._clock = clock
        self.nonce = 0
        self.cumulative_amount = 0
        self.session_id: str | None = None
        self.session_baseline = 0
        self.count = 0

    @property
    def address(self) -> str:
        return self.account.address

    def resume_from(self, *, paid: int, nonce: int) -> None:
        self.nonce, self.cumulative_amount = nonce, paid

    def start_session(self, session_id: str | None = None) -> str:
        self.session_id = session_id or uuid.uuid4().hex
        self.session_baseline, self.count = self.cumulative_amount, 0
        return self.session_id

    def offer_request(self) -> dict[str, Any]:
        if self.session_id is None:
            self.start_session()
        return {"channel": self.config.channel, "sessionId": self.session_id, "nonce": self.nonce + 1,
                "baseline": self.session_baseline, "profile": self.profile.id}

    # -- verification ------------------------------------------------------------------

    def verify(self, offer: dict[str, Any]) -> Voucher:
        """All checks before countersigning. Raises BuyerRefused; returns the voucher."""
        p, c = self.profile, self.config
        try:
            ov, f = offer["voucher"], offer["service"]
            v = Voucher(channel=ov["channel"], nonce=int(ov["nonce"]), cumulativeAmount=int(ov["cumulativeAmount"]),
                        serviceRef=ov["serviceRef"], deadline=int(ov["deadline"]))
            reading = offer["reading"]
            count = int(f["cumulativeReadings"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BuyerRefused("bad_offer", f"malformed offer: {type(exc).__name__}") from exc
        if to_checksum_address(v.channel) != to_checksum_address(c.channel):
            raise BuyerRefused("wrong_channel", "offer is for another channel")
        if f.get("towerId") != p.simulator.tower_id:
            raise BuyerRefused("wrong_tower", "offer is from another tower")
        if f.get("sessionId") != self.session_id:
            raise BuyerRefused("count_mismatch", "offer is for another session")
        if bytes(HexBytes(f["readingHash"])) != keccak(reading.encode("utf-8")):
            raise BuyerRefused("reading_hash_mismatch", "readingHash does not cover the reading")
        try:
            reading_signer = recover_sensor_reading_signer(
                offer["sigReading"], channel=v.channel, tower_id=f["towerId"], session_id=f["sessionId"],
                cumulative_readings=count, reading_hash=f["readingHash"], timestamp=int(f["timestamp"]),
                chain_id=c.chain_id, verifying_contract=c.verifying_contract)
            voucher_signer = self._recover(v, offer["sigMerchant"])
        except Exception as exc:  # malformed signatures are refusals, not crashes
            raise BuyerRefused("bad_sensor_signature", f"signature not recoverable: {type(exc).__name__}") from exc
        if reading_signer != self.sensor or voucher_signer != self.sensor:
            raise BuyerRefused("bad_sensor_signature", "reading or voucher not signed by the pinned sensor")
        try:
            ref = p.service_ref(f)
        except (KeyError, ValueError, TypeError) as exc:
            raise BuyerRefused("serviceRef_mismatch", f"service fields do not hash: {exc}") from exc
        if ref != bytes(v.serviceRef):
            raise BuyerRefused("serviceRef_mismatch", "serviceRef does not match the service fields")
        if count != self.count + 1 or int(f["cumulativeUnits"]) != count:
            raise BuyerRefused("count_mismatch", f"offer counts {count} readings, buyer received {self.count + 1}")
        if v.nonce != self.nonce + 1:
            raise BuyerRefused("stale_nonce", f"offer nonce {v.nonce}, buyer's next is {self.nonce + 1}")
        if v.cumulativeAmount != self.session_baseline + p.amount(count):
            raise BuyerRefused("amount_mismatch", f"{v.cumulativeAmount} != baseline + price x {count}")
        now = self._clock()
        if not now < v.deadline <= now + MAX_DEADLINE_S:
            raise BuyerRefused("bad_deadline", f"deadline {v.deadline} not within ({now:.0f}, +{MAX_DEADLINE_S} s]")
        return v

    def _recover(self, v: Voucher, sig: str) -> str:
        from eth_account import Account

        return Account.recover_message(self._signable(v), signature=HexBytes(sig))

    def _signable(self, v: Voucher):
        return encode_typed_data(full_message=v.to_typed_data(
            chain_id=self.config.chain_id, verifying_contract=self.config.verifying_contract))

    # -- countersign -------------------------------------------------------------------

    def countersign(self, offer: dict[str, Any], *, hold: bool = False, close: bool = False,
                    verified: Voucher | None = None) -> dict[str, Any]:
        """Verify (unless `verified` is the result of `verify(offer)`), then sign. Advances the
        buyer's state only after a successful verification."""
        v = verified if verified is not None else self.verify(offer)
        sig = HexBytes(self.account.sign_message(self._signable(v)).signature).to_0x_hex()
        self.nonce, self.cumulative_amount, self.count = v.nonce, v.cumulativeAmount, self.count + 1
        body = {"voucher": offer["voucher"], "sigDevice": sig, "sigMerchant": offer["sigMerchant"],
                "profile": self.profile.id, "service": offer["service"]}
        if hold:
            body["hold"] = True
        if close:
            body["close"] = True
        return body

    def buy(self, transport: Any, *, hold: bool = False) -> Purchase:
        """One reading end to end: offer request (t0), verify + countersign (t1), POST /voucher.
        Latency from the offer request (t4 - t0) and from the voucher POST (t4 - t_send,
        transport.last_marks) are both available, so sensor_data can be compared with
        ev_charging on the same path segment (author, G2)."""
        t0 = self._clock()
        m0 = time.perf_counter()
        offer = transport.request_offer(self.offer_request())
        m1 = time.perf_counter()
        t_offer = self._clock()
        v = self.verify(offer)
        m2 = time.perf_counter()
        body = self.countersign(offer, hold=hold, verified=v)
        t1 = self._clock()
        body["t0"], body["t1"] = t0, t1
        purchase = Purchase(reading=offer["reading"], body=body, t0=t0, t_offer=t_offer, t1=t1,
                            offer_ms=round((m1 - m0) * 1000, 3), reading_verify_ms=round((m2 - m1) * 1000, 3))
        purchase.response = transport.send_body(body)
        return purchase
