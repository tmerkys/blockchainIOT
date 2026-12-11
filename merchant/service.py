"""Merchant service (v3 F3): the third signer as its own process, with its own meter.

    MERCHANT_ENV_FILE=/etc/iotpay-merchant/merchant.env \\
        python -m uvicorn merchant.service:app --host 0.0.0.0 --port 8100

The merchant key lives only in this service's env file (mode 600, owned by the
`merchant` user on the Pi; see deploy/merchant.service and docs/merchant-deploy.md).
It is never on the device and never on the gateway PC.

Flow (F3-I): Pi -> gateway; the gateway asks POST /countersign; gateway -> chain.
The merchant countersigns only if its OWN meter agrees with the device's cumulative
session reading (F3-G):

    |units_device - units_merchant| <= tolerance x units_merchant + timing allowance

with tolerance = 2 x meter_noise x 1.1 and the allowance = timing_slack_s of
max-rate energy, both derived from its own copy of the profile. Requests are
accepted only from allowlisted addresses (the gateway; mTLS follows in F4).
"""

from __future__ import annotations

import ipaddress
import math
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import is_address, to_checksum_address
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from hexbytes import HexBytes
from pydantic import BaseModel, ConfigDict, Field

from merchant.meter import MerchantMeter
from merchant.sensor import FaultIn, OfferRequest, SellerRefused
from shared.profiles import ServiceProfile, get_profile
from shared.voucher import Voucher, sign_open_terms

log = logging.getLogger(__name__)

AMOUNT_TOLERANCE_WEI = 1


class MerchantRefused(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason = code, f"{code}: {reason}"


class RateIn(BaseModel):
    """v3.1 G4 P3 rate switch body (module level, so FastAPI resolves it: ai_errors #38b, #43)."""
    model_config = ConfigDict(extra="forbid")
    channel: str
    factor: float


@dataclass
class MerchantConfig:
    private_key: str = field(repr=False)
    payout: str
    chain_id: int
    verifying_contract: str
    profile_id: str
    allowed: list[str]
    location: str = "pi_separate_process"
    clock_skew_s: float = 2.0
    consent_ttl_s: int = 3600
    gain_seed: int | None = None
    sensor_fault: bool = False  # v3.1 D2: MERCHANT_SENSOR_FAULT=1, the sensorfault instance only
    rate_switch: bool = False  # v3.1 G4 P3 "attestor agrees": MERCHANT_RATE_SWITCH=1, PC-local instances only

    @classmethod
    def from_env(cls, env: dict[str, str]) -> "MerchantConfig":
        def need(k: str) -> str:
            v = (env.get(k) or "").strip()
            if not v:
                raise SystemExit(f"merchant service: {k} is not set")
            return v

        def addr(k: str) -> str:
            v = need(k)
            if not is_address(v) or len(v.removeprefix("0x")) != 40:
                raise SystemExit(f"merchant service: {k} is not a 20-byte address")  # value never echoed
            return to_checksum_address(v)

        allowed = [a.strip() for a in need("MERCHANT_ALLOWED_IPS").split(",") if a.strip()]
        for i, entry in enumerate(allowed, 1):
            # A placeholder or typo here must stop the service, not silently refuse
            # everyone (or, worse, match something unintended). Entries are not secret.
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError:
                raise SystemExit(
                    f"merchant service: MERCHANT_ALLOWED_IPS entry {i} ({entry!r}) is not a valid IP or CIDR"
                ) from None
        return cls(
            private_key=need("MERCHANT_PRIVATE_KEY"),
            payout=addr("MERCHANT_PAYOUT_ADDRESS"),
            chain_id=int(need("MERCHANT_CHAIN_ID")),
            verifying_contract=addr("MERCHANT_VERIFYING_CONTRACT"),
            profile_id=env.get("MERCHANT_SERVICE_PROFILE", "").strip() or "ev_charging",
            allowed=allowed,
            location=env.get("MERCHANT_LOCATION", "").strip() or "pi_separate_process",
            clock_skew_s=float(env.get("MERCHANT_CLOCK_SKEW_S", "2.0")),
            consent_ttl_s=int(env.get("MERCHANT_CONSENT_TTL_S", "3600")),
            gain_seed=int(env["MERCHANT_GAIN_SEED"]) if env.get("MERCHANT_GAIN_SEED") else None,
            sensor_fault=(env.get("MERCHANT_SENSOR_FAULT") or "").strip() == "1",
            rate_switch=(env.get("MERCHANT_RATE_SWITCH") or "").strip() == "1",
        )


# --- request models: extra fields are refused (F3-H: no gateway-supplied start) --------


class VoucherIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: str
    nonce: int
    cumulativeAmount: int
    serviceRef: str
    deadline: int


class CountersignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voucher: VoucherIn
    profile: str
    service: dict[str, Any]
    t0: float = Field(description="device clock, seconds; used ONLY for the ±skew check")


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str
    gateway: str


@dataclass
class _Chan:
    first_baseline: int
    last_nonce: int
    last_amount: int
    last_ref: bytes
    last_sig: str
    session_id: str
    session_baseline: int
    # Channel-level comparison (docs/ai_errors.md #15): readings of finished sessions,
    # the current session's last accepted readings, and when (merchant clock).
    closed_dev: int = 0
    closed_mer: float = 0.0
    last_dev: int = 0
    last_mer: float = 0.0
    last_seen: float = 0.0
    finished: set = field(default_factory=set)


class Merchant:
    """Countersigning logic, separate from HTTP so it can be tested directly."""

    def __init__(self, config: MerchantConfig, *, clock: Callable[[], float] = time.time,
                 profile: ServiceProfile | None = None) -> None:
        self.config = config
        self.account = Account.from_key(config.private_key)
        self.profile = profile or get_profile(config.profile_id)
        self.meter = MerchantMeter(self.profile, clock=clock, seed=config.gain_seed)
        self._clock = clock
        # v3.1 G2: a seller-first profile (sensor_data) sells offers instead of countersigning.
        self.seller = None
        if self.profile.first_signer == "seller":
            from merchant.sensor import SensorSeller

            self.seller = SensorSeller(self, clock=clock, fault_enabled=config.sensor_fault)
        elif config.sensor_fault:
            raise SystemExit("MERCHANT_SENSOR_FAULT=1 is only for a seller-first (sensor) instance")
        if config.rate_switch and self.profile.first_signer != "buyer":
            raise SystemExit("MERCHANT_RATE_SWITCH=1 is only for a buyer-first attestor (toll / agent)")
        self._chans: dict[str, _Chan] = {}
        self._lock = threading.Lock()

    @property
    def address(self) -> str:
        return self.account.address

    def countersign(self, req: CountersignRequest) -> dict[str, Any]:
        p = self.profile
        if self.seller is not None:
            raise MerchantRefused("seller_first", f"{p.id} is seller-first: the sensor signs offers (POST /offer)")
        if req.profile != p.id:
            raise MerchantRefused("profile_mismatch", f"merchant serves {p.id!r}, request says {req.profile!r}")
        v = Voucher(**req.voucher.model_dump())
        try:
            session = str(req.service["sessionId"])
            units_dev = int(req.service["cumulativeUnits"])
            ref = p.service_ref(req.service)
        except (KeyError, ValueError, TypeError) as exc:
            raise MerchantRefused("serviceRef_mismatch", f"service fields do not hash: {exc}") from exc
        if ref != bytes(v.serviceRef):
            raise MerchantRefused("serviceRef_mismatch", "serviceRef does not match the service fields")
        channel = to_checksum_address(v.channel)
        amount = int(v.cumulativeAmount)

        with self._lock:
            st = self._chans.get(channel)
            if st is not None and v.nonce == st.last_nonce:
                if amount == st.last_amount and bytes(v.serviceRef) == st.last_ref:
                    # The same voucher again (channel mode: the last held voucher sent with
                    # close, possibly minutes later). No new reading, so no clock check: it
                    # gets the signature it already earned.
                    return self._reply(st.last_sig, units_dev, None, resubmission=True)
                raise MerchantRefused("stale_nonce", f"nonce {v.nonce} already countersigned with other content")
            if st is not None and v.nonce < st.last_nonce:
                raise MerchantRefused("stale_nonce", f"nonce {v.nonce} < countersigned {st.last_nonce}")

            now = self._clock()
            if abs(req.t0 - now) > self.config.clock_skew_s:
                raise MerchantRefused("clock_skew", f"device t0 is {req.t0 - now:+.3f} s from the merchant clock "
                                                    f"(limit ±{self.config.clock_skew_s:g} s)")

            # --- the merchant's own reading (own model, own gain, own clock) ---------
            # Compared at CHANNEL level: finished sessions' readings + this session's.
            # Per-session comparison let a new session per voucher collect a fresh
            # window and allowance each time (docs/ai_errors.md #15).
            if st is None:
                closed_dev, closed_mer, not_before = 0, 0.0, None
            elif session == st.session_id:
                closed_dev, closed_mer, not_before = st.closed_dev, st.closed_mer, None
            else:
                if session in st.finished:
                    raise MerchantRefused("session_reused", f"session {session!r} already ended on this channel")
                closed_dev, closed_mer = st.closed_dev + st.last_dev, st.closed_mer + st.last_mer
                not_before = st.last_seen
            # Exact per-session readings are summed; a counter floors only the CHANNEL total (whole
            # segments / requests over the channel's whole service). Flooring each session's reading
            # lost up to one unit per session, so an honest multi-session channel drifted past the
            # one-unit allowance (P1 dry run 2026-12-02, ai_errors #46).
            units_exact = self.meter.reading(channel, session, not_before=not_before, exact=True)
            units_mer = float(math.floor(units_exact)) if p.counter else units_exact  # reply: as before
            total_dev, total_mer = closed_dev + units_dev, closed_mer + units_exact
            if p.counter:
                total_mer = float(math.floor(total_mer))
            allowed = p.meter_tolerance * total_mer + p.meter_timing_allowance_units
            # Under-claims only (device < merchant), counters only: each FINISHED session may leave
            # less than one unit unbilled, the partial unit in progress when it ended (the device
            # bills whole units; the merchant's exact sum keeps the fraction). This adds no room for
            # over-claims, which stay bounded at channel level as before (#15, #46).
            finished = (len(st.finished) + (session != st.session_id)) if st is not None else 0
            under_slack = finished if p.counter else 0
            diff = total_dev - total_mer
            if diff > allowed or -diff > allowed + under_slack:
                raise MerchantRefused(
                    "meter_mismatch",
                    f"channel total: device {total_dev} {p.unit} vs merchant {total_mer:.0f} {p.unit}: "
                    f"differs by {diff:+.0f}, allowed "
                    f"{f'±{allowed:.0f}' if not under_slack else f'+{allowed:.0f} / -{allowed + under_slack:.0f}'} "
                    f"({p.meter_tolerance:.2%} + {p.meter_timing_allowance_units:.0f}"
                    f"{f'; {under_slack} finished sessions' if under_slack else ''})",
                )

            # --- the amount is what the device's units cost, from the session baseline --
            priced = p.amount(units_dev)
            if st is not None and session == st.session_id:
                baseline = st.session_baseline
                if abs(amount - (baseline + priced)) > AMOUNT_TOLERANCE_WEI:
                    raise MerchantRefused("amount_mismatch", f"{amount} != baseline {baseline} + price {priced}")
            else:
                baseline = amount - priced
                lo = st.first_baseline if st is not None else 0
                hi = st.last_amount if st is not None else baseline
                if baseline < 0 or not lo - AMOUNT_TOLERANCE_WEI <= baseline <= hi + AMOUNT_TOLERANCE_WEI:
                    raise MerchantRefused("amount_mismatch", f"session baseline {baseline} outside [{lo}, {hi}]")

            sig = self._sign(v)
            if st is None:
                st = self._chans[channel] = _Chan(baseline, v.nonce, amount, bytes(v.serviceRef), sig, session, baseline)
            else:
                if session != st.session_id:
                    st.finished.add(st.session_id)
                st.last_nonce, st.last_amount, st.last_ref, st.last_sig = v.nonce, amount, bytes(v.serviceRef), sig
                st.session_id, st.session_baseline = session, baseline
            st.closed_dev, st.closed_mer = closed_dev, closed_mer
            st.last_dev, st.last_mer, st.last_seen = units_dev, units_exact, now
            return self._reply(sig, units_dev, units_mer)

    def _sign(self, v: Voucher) -> str:
        msg = encode_typed_data(full_message=v.to_typed_data(
            chain_id=self.config.chain_id, verifying_contract=self.config.verifying_contract))
        return HexBytes(self.account.sign_message(msg).signature).to_0x_hex()

    def _reply(self, sig: str, units_dev: int, units_mer: float | None, resubmission: bool = False) -> dict[str, Any]:
        return {
            "sigMerchant": sig, "merchant": self.address, "location": self.config.location,
            "profile": self.profile.id, "deviceUnits": units_dev,
            "merchantUnits": None if units_mer is None else round(units_mer, 3), "resubmission": resubmission,
        }

    def consent(self, req: ConsentRequest) -> dict[str, Any]:
        """OpenTerms consent for a channel. The payout is the merchant's own (config),
        never taken from the request; the deadline is its own clock + ttl."""
        for name, a in (("device", req.device), ("gateway", req.gateway)):
            if not is_address(a):
                raise MerchantRefused("bad_request", f"{name} is not an address")
        deadline = int(self._clock()) + self.config.consent_ttl_s
        sig = sign_open_terms(self.account, device=req.device, gateway=req.gateway, payout=self.config.payout,
                              deadline=deadline, chain_id=self.config.chain_id,
                              verifying_contract=self.config.verifying_contract)
        return {"merchant": self.address, "payout": self.config.payout, "deadline": deadline,
                "consent": HexBytes(sig).to_0x_hex(), "verifyingContract": self.config.verifying_contract,
                "chainId": self.config.chain_id}


def _allowed(host: str | None, allowed: list[str]) -> bool:
    if host is None:
        return False
    for a in allowed:
        if host == a:
            return True
        try:
            if ipaddress.ip_address(host) in ipaddress.ip_network(a, strict=False):
                return True
        except ValueError:
            continue
    return False


def create_app(merchant: Merchant) -> FastAPI:
    app = FastAPI(title="iotpay merchant", version="0.1.0")
    app.state.merchant = merchant

    @app.middleware("http")
    async def allowlist(request: Request, call_next):
        host = request.client.host if request.client else None
        if not _allowed(host, merchant.config.allowed):
            log.warning("refused request from %s (not in MERCHANT_ALLOWED_IPS)", host)
            return JSONResponse(status_code=403, content={"code": "forbidden", "reason": "not an allowed client"})
        return await call_next(request)

    @app.exception_handler(MerchantRefused)
    async def _refused(request: Request, exc: MerchantRefused) -> JSONResponse:
        log.info("refused: %s", exc.reason)
        return JSONResponse(status_code=422, content={"code": exc.code, "reason": exc.reason})

    @app.post("/countersign")
    def countersign(req: CountersignRequest) -> dict[str, Any]:
        return merchant.countersign(req)

    @app.post("/consent")
    def consent(req: ConsentRequest) -> dict[str, Any]:
        return merchant.consent(req)

    @app.exception_handler(SellerRefused)
    async def _seller_refused(request: Request, exc: SellerRefused) -> JSONResponse:
        log.info("offer refused: %s", exc.reason)
        return JSONResponse(status_code=422, content={"code": exc.code, "reason": exc.reason})

    @app.post("/offer")
    def offer(req: OfferRequest) -> dict[str, Any]:
        """v3.1 G2 (seller-first): the next signed reading and voucher for a channel."""
        if merchant.seller is None:
            raise MerchantRefused("not_seller_first", f"{merchant.profile.id} is buyer-first; use /countersign")
        return merchant.seller.offer(req)

    if merchant.seller is not None and merchant.seller.fault_enabled:

        @app.post("/fault")
        def fault(req: FaultIn) -> dict[str, Any]:
            """v3.1 D2: the dishonest sensor's per-channel fault switch. Exists ONLY on an instance
            started with MERCHANT_SENSOR_FAULT=1 (iotpay-merchant@sensorfault)."""
            log.warning("sensor fault set: %s", req.model_dump())
            return merchant.seller.set_fault(req)

    if merchant.config.rate_switch:

        @app.post("/rate")
        def rate(req: RateIn) -> dict[str, Any]:
            """v3.1 G4 P3: the service on this channel really runs at `factor` x nominal, so this
            attestor's own meter agrees with a device at that rate. Exists ONLY on an instance
            started with MERCHANT_RATE_SWITCH=1 (PC-local "attestor agrees" instances)."""
            if not 0.1 <= req.factor <= 10.0:
                raise MerchantRefused("bad_rate", "factor must be in [0.1, 10]")
            log.warning("attestor rate set: %s", req.model_dump())
            merchant.meter.set_factor(req.channel, req.factor)
            return {"channel": to_checksum_address(req.channel), "factor": req.factor, "merchant": merchant.address}

    @app.get("/health")
    def health() -> dict[str, Any]:
        c = merchant.config
        out = {"status": "ok", "merchant": merchant.address, "payout": c.payout, "location": c.location,
               "profile": merchant.profile.id, "chainId": c.chain_id, "verifyingContract": c.verifying_contract,
               "time": time.time()}
        if c.sensor_fault:
            out["sensorFault"] = True
        if c.rate_switch:
            out["rateSwitch"] = True
        return out

    return app


def _load_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def app_from_env() -> FastAPI:
    path = os.environ.get("MERCHANT_ENV_FILE")
    env = {**_load_env_file(Path(path)), **{k: v for k, v in os.environ.items() if k.startswith("MERCHANT_")}} \
        if path else dict(os.environ)
    return create_app(Merchant(MerchantConfig.from_env(env)))


app = app_from_env() if os.environ.get("MERCHANT_ENV_FILE") else None
