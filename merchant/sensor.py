"""Sensor seller (v3.1 G2, profile `sensor_data`, first_signer = seller).

The sensor runs as the merchant service (merchant role, its own key, its own process and
user on the Pi). Per offer it takes its next sample (at most one per `sample_interval_s`
per channel), builds the voucher, and signs both the voucher (sigMerchant, the signature
the contract needs) and the reading (EIP-712 `SensorReading`, shared/voucher.py).

Message flow (docs/decisions.md, G2): buyer -> gateway POST /offer -> sensor POST /offer
(existing mTLS link) -> offer relayed back -> buyer verifies and countersigns -> buyer ->
gateway POST /voucher -> gateway checks (device sig, F2 policy, merchant sig by recovery,
"this is an offer I relayed") and countersigns -> chain or hold.

**Fair exchange (author's required change).** The buyer sees the reading before it pays,
which a seller-first flow cannot avoid. It is bounded: the sensor keeps at most ONE unpaid
offer per channel. It issues offer n+1 only when the gateway's next /offer call reports
that offer n was accepted (`lastAccepted` = its {nonce, cumulativeAmount}, from the
gateway's relay record); otherwise it refuses with `unpaid_offer` and issues nothing. A
buyer that takes a reading and never pays costs the sensor exactly one reading per channel.
Residual: a gateway colluding with the buyer can report an acceptance that never happened;
the bound then relies on the gateway (a limitation of the study).

State is in memory, like the merchant's (docs/decisions.md, "Merchant state is in memory
only"): a restart forgets every channel's unpaid offer.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from eth_utils import keccak, to_checksum_address
from hexbytes import HexBytes
from pydantic import BaseModel, ConfigDict

from shared.voucher import Voucher, sign_sensor_reading

OFFER_DEADLINE_S = 300  # voucher validity, as the device agent's DEFAULT_DEADLINE_SECONDS

# v3.1 G4 decision D2: a DISHONEST sensor for the live P3 violation trials. Only a merchant
# started with MERCHANT_SENSOR_FAULT=1 (the separate `iotpay-merchant@sensorfault` instance, its own
# throwaway key, its own gateway and channels) has a fault switch at all; the honest sensor never
# does (no /fault route, no fault state). Modes, set per channel by POST /fault:
#   fast        sells readings without waiting for the sampling interval (over-rate)
#   overcount   after `after` honest readings, claims cumulativeReadings x (1 + pct/100) (count vs buyer)
#   wrong_key   signs the reading with another (in-memory throwaway) key (bad sensor signature)
FAULT_MODES = ("fast", "overcount", "wrong_key")


class FaultIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: str
    mode: str
    pct: float = 0.0
    after: int = 0


class AcceptedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: int
    cumulativeAmount: int


class OfferRequest(BaseModel):
    """What the gateway forwards: the buyer's request plus the gateway's own record of the
    last offer it saw accepted on this channel (None if none)."""

    model_config = ConfigDict(extra="forbid")
    channel: str
    sessionId: str
    nonce: int
    baseline: int
    profile: str
    lastAccepted: AcceptedIn | None = None


@dataclass
class _Offered:
    nonce: int
    amount: int
    session_id: str
    payload: dict[str, Any]


@dataclass
class _SellerChan:
    session_id: str
    session_baseline: int
    count: int = 0  # readings offered in the current session
    last_k: int = -1  # last sample index sold on this channel
    last_wall: float | None = None  # sensor clock when that sample was sold
    offered: _Offered | None = None  # the one unpaid offer, if any
    accepted: tuple[int, int] | None = None  # (nonce, amount) the gateway reported accepted
    finished: set = field(default_factory=set)


class SellerRefused(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, f"{code}: {reason}"


class SensorSeller:
    def __init__(self, merchant: Any, *, clock: Callable[[], float] = time.time,
                 sleep_fn: Callable[[float], None] = time.sleep, fault_enabled: bool = False) -> None:
        self.fault_enabled = fault_enabled
        self._faults: dict[str, FaultIn] = {}
        self._fault_key = None
        if fault_enabled:
            from eth_account import Account

            self._fault_key = Account.create()  # wrong_key: a key no channel names; in memory only
        self.m = merchant  # the Merchant: key, config (chain, contract, location), profile
        self.profile = merchant.profile
        self.interval = self.profile.simulator.tick_seconds
        self.tower_id = self.profile.simulator.tower_id
        self._clock, self._sleep = clock, sleep_fn
        self._chans: dict[str, _SellerChan] = {}
        self._lock = threading.Lock()

    # -- the simulated measurement -------------------------------------------------------

    def reading(self, k: int) -> str:
        """Sample k as canonical JSON text (what readingHash covers, byte for byte)."""
        h = hashlib.blake2b(f"{self.profile.simulator.charger_seed}|{k}".encode(), digest_size=8).digest()
        u = int.from_bytes(h, "big") / float(2**64 - 1)
        return json.dumps({"towerId": self.tower_id, "sample": k, "t": self.sample_time(k),
                           "temperatureC": round(15.0 + 10.0 * u, 2)}, separators=(",", ":"), sort_keys=True)

    def sample_time(self, k: int) -> int:
        return int(k * self.interval)

    # -- D2 fault switch (MERCHANT_SENSOR_FAULT=1 instances only) ----------------------------

    def set_fault(self, req: FaultIn) -> dict[str, Any]:
        if not self.fault_enabled:  # defence in depth: the honest app has no /fault route at all
            raise SellerRefused("no_fault_switch", "this sensor has no fault switch")
        if req.mode not in FAULT_MODES:
            raise SellerRefused("bad_fault", f"mode must be one of {FAULT_MODES}")
        channel = to_checksum_address(req.channel)
        with self._lock:
            self._faults[channel] = req
        return {"channel": channel, "fault": req.model_dump(exclude={"channel"}), "merchant": self.m.address}

    def _fault(self, channel: str) -> FaultIn | None:
        return self._faults.get(channel) if self.fault_enabled else None

    # -- offer -------------------------------------------------------------------------------

    def offer(self, req: OfferRequest) -> dict[str, Any]:
        if req.profile != self.profile.id:
            raise SellerRefused("profile_mismatch", f"sensor serves {self.profile.id!r}, request says {req.profile!r}")
        channel = to_checksum_address(req.channel)

        # Wait OUTSIDE the lock until a full interval has passed since the last sample sold on
        # this channel. Not just the next grid boundary: that can be 0.1 s after a channel's
        # first sample, and the gateway (min of device and its own clock) would refuse an
        # honest buyer as implausible_rate (docs/ai_errors.md #37).
        with self._lock:
            st = self._chans.get(channel)
            last_wall = st.last_wall if st is not None else None
            fault = self._fault(channel)
        now = self._clock()
        if fault is not None and fault.mode == "fast":
            last_wall = None  # D2 over-rate: sell now, whatever the sampling interval
        if last_wall is not None and now < last_wall + self.interval:
            self._sleep(last_wall + self.interval - now)
            now = max(self._clock(), last_wall + self.interval)

        with self._lock:
            st = self._chans.get(channel)
            acc = (req.lastAccepted.nonce, req.lastAccepted.cumulativeAmount) if req.lastAccepted else None

            # --- fair exchange: at most one unpaid offer per channel -----------------------
            if st is not None and st.offered is not None:
                o = st.offered
                if acc == (o.nonce, o.amount):
                    st.accepted, st.offered = acc, None  # offer n was paid (settled or held)
                elif req.nonce == o.nonce and req.sessionId == o.session_id:
                    return {**o.payload, "repeat": True}  # same offer again (lost reply): no new reading
                else:
                    raise SellerRefused(
                        "unpaid_offer",
                        f"offer nonce {o.nonce} ({o.amount} wei) was not accepted by the gateway "
                        f"(last accepted: {acc}); no further readings on this channel",
                    )
            elif st is not None and acc is not None and acc != st.accepted:
                raise SellerRefused("bad_acceptance", f"gateway reports {acc} accepted, sensor offered {st.accepted}")

            # --- nonce, session and baseline ----------------------------------------------
            if st is None:
                # First offer on the channel: the buyer's nonce and baseline, as the v3 merchant
                # takes a first baseline (no chain access); the gateway's F2 policy checks the
                # baseline against the contract's `paid`.
                if req.nonce < 1 or req.baseline < 0:
                    raise SellerRefused("bad_request", "nonce >= 1 and baseline >= 0 required")
                st = _SellerChan(session_id=req.sessionId, session_baseline=req.baseline)
                self._chans[channel] = st
                nonce = req.nonce
            else:
                nonce = st.accepted[0] + 1
                if req.nonce != nonce:
                    raise SellerRefused("stale_nonce", f"next nonce on this channel is {nonce}, buyer asked {req.nonce}")
                if req.sessionId != st.session_id:
                    if req.sessionId in st.finished:
                        raise SellerRefused("session_reused", f"session {req.sessionId!r} already ended")
                    st.finished.add(st.session_id)
                    st.session_id, st.session_baseline, st.count = req.sessionId, st.accepted[1], 0
                if req.baseline != st.session_baseline:
                    raise SellerRefused("amount_mismatch",
                                        f"session baseline is {st.session_baseline}, buyer says {req.baseline}")

            # --- sample, voucher, two signatures ----------------------------------------------
            k = max(math.floor(now / self.interval), st.last_k + 1)
            reading = self.reading(k)
            reading_hash = keccak(reading.encode("utf-8"))
            count = st.count + 1
            if fault is not None and fault.mode == "overcount" and st.count >= fault.after:
                count = max(count + 1, int(count * (1 + fault.pct / 100.0)))  # D2: claims more than delivered
            ts = self.sample_time(k)
            fields = {"sessionId": st.session_id, "cumulativeUnits": count, "cumulativeReadings": count,
                      "timestamp": ts, "readingHash": HexBytes(reading_hash).to_0x_hex(), "towerId": self.tower_id}
            amount = st.session_baseline + self.profile.amount(count)
            v = Voucher(channel=channel, nonce=nonce, cumulativeAmount=amount,
                        serviceRef=self.profile.service_ref(fields), deadline=int(now) + OFFER_DEADLINE_S)
            c = self.m.config
            signer = self._fault_key if fault is not None and fault.mode == "wrong_key" else self.m.account
            sig_reading = sign_sensor_reading(
                signer, channel=channel, tower_id=self.tower_id, session_id=st.session_id,
                cumulative_readings=count, reading_hash=reading_hash, timestamp=ts,
                chain_id=c.chain_id, verifying_contract=c.verifying_contract)
            payload = {
                "voucher": {"channel": channel, "nonce": nonce, "cumulativeAmount": str(amount),
                            "serviceRef": HexBytes(v.serviceRef).to_0x_hex(), "deadline": v.deadline},
                "sigMerchant": self.m._sign(v),
                "reading": reading,
                "sigReading": HexBytes(sig_reading).to_0x_hex(),
                "service": fields,
                "merchant": self.m.address, "location": c.location, "profile": self.profile.id,
                "repeat": False,
            }
            if self.fault_enabled:  # recorded in every response of a fault instance (D2)
                payload["sensorFault"] = (f"{fault.mode}:{fault.pct:g}@{fault.after}" if fault is not None else "none")
            st.count, st.last_k, st.last_wall = count, k, now
            st.offered = _Offered(nonce=nonce, amount=amount, session_id=st.session_id, payload=payload)
            return payload
