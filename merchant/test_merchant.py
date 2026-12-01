"""v3 F3: the merchant as its own service with its own meter.

The device side of every test is the real device meter (`KwhMeter.from_profile`)
reading the shared charger model on a controllable clock, so "honest" here means
exactly what the Pi does, with its own gain error.
"""

import random
import sys
from pathlib import Path

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from merchant.service import (  # noqa: E402
    CountersignRequest,
    Merchant,
    MerchantConfig,
    MerchantRefused,
    create_app,
)
from sensor import KwhMeter  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

EV = get_profile("ev_charging")
CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"
T_START = 1_800_000_000.0


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _config(**kw) -> MerchantConfig:
    base = dict(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                verifying_contract=CONTRACT, profile_id="ev_charging", allowed=["testclient"],
                gain_seed=7)
    base.update(kw)
    return MerchantConfig(**base)


class Rig:
    """A device meter and a merchant on their own clocks; the merchant's clock runs
    `latency` behind the device's t0 (the request's trip through the gateway)."""

    def __init__(self, *, device_seed=3, merchant_seed=7, session="s1"):
        self.dev_clock = Clock(T_START)
        self.mer_clock = Clock(T_START)
        self.meter = KwhMeter.from_profile(EV, seed=device_seed)
        self.meter.time_fn = self.dev_clock
        self.meter.start_session(session)
        self.merchant = Merchant(_config(gain_seed=merchant_seed), clock=self.mer_clock)
        self.nonce = 0

    def tick(self, dt=2.0, latency=0.05, *, inflate=1.0, t0_shift=0.0, extra_service=None):
        self.dev_clock.t += dt
        ev = self.meter.tick()
        self.nonce += 1
        units = int(ev.cumulative_mwh * inflate)
        fields = {"sessionId": ev.session_id, "cumulativeUnits": units, "timestamp": ev.timestamp,
                  **(extra_service or {})}
        req = CountersignRequest(
            voucher={"channel": CHANNEL, "nonce": self.nonce, "cumulativeAmount": EV.amount(units),
                     "serviceRef": "0x" + EV.service_ref(fields).hex(), "deadline": int(self.dev_clock.t) + 300},
            profile="ev_charging", service=fields, t0=self.dev_clock.t + t0_shift,
        )
        self.mer_clock.t = self.dev_clock.t + latency
        return req


def _code(fn):
    with pytest.raises(MerchantRefused) as exc:
        fn()
    return exc.value.code


# --- signs on agreement -----------------------------------------------------------------


def test_honest_session_is_countersigned_under_variable_latency():
    """200 ticks, 2 s apart, request latency 20-200 ms varying per voucher."""
    rig, rng = Rig(), random.Random(1)
    for _ in range(200):
        req = rig.tick(latency=rng.uniform(0.02, 0.2))
        out = rig.merchant.countersign(req)
        assert out["sigMerchant"].startswith("0x")


@pytest.mark.parametrize("device_seed,merchant_seed", [(1, 2), (5, 9), (11, 3), (42, 42)])
def test_honest_devices_with_any_gain_error_are_countersigned(device_seed, merchant_seed):
    rig = Rig(device_seed=device_seed, merchant_seed=merchant_seed)
    for _ in range(60):
        rig.merchant.countersign(rig.tick(latency=0.1))


def test_resubmitting_the_same_voucher_returns_the_same_signature():
    rig = Rig()
    req = rig.tick()
    first = rig.merchant.countersign(req)
    rig.mer_clock.t += 30  # later: a fresh reading would differ; a resubmission must not re-read
    again = rig.merchant.countersign(req)
    assert again["sigMerchant"] == first["sigMerchant"] and again["resubmission"]


# --- refuses on disagreement ------------------------------------------------------------


def test_device_over_reporting_is_refused_meter_mismatch():
    """Author's required test (F3-F): the device inflates its reading; the merchant,
    reading only its own meter, refuses."""
    rig = Rig()
    for _ in range(30):
        rig.merchant.countersign(rig.tick())
    assert _code(lambda: rig.merchant.countersign(rig.tick(inflate=1.03))) == "meter_mismatch"


def test_device_under_reporting_is_refused_too():
    rig = Rig()
    for _ in range(30):
        rig.merchant.countersign(rig.tick())
    assert _code(lambda: rig.merchant.countersign(rig.tick(inflate=0.97))) == "meter_mismatch"


def test_residual_over_claim_within_tolerance_is_signed():
    """Documented residual (F3-G): a device can over-claim by up to the tolerance."""
    rig = Rig(device_seed=1, merchant_seed=1)  # same gain draw: meters agree closely
    for _ in range(100):
        rig.merchant.countersign(rig.tick())
    rig.merchant.countersign(rig.tick(inflate=1.005))


def test_merchant_reading_ignores_everything_in_the_request():
    """F3-F hard rule: for the same merchant clock, the merchant's reading is the same
    whatever t0 (within skew) or extra service fields the request carries."""
    outs = []
    for t0_shift, extra in [(0.0, None), (1.5, {"note": "x"}), (-1.9, {"sessionStart": 1.0, "energyUnits": 10**9})]:
        rig = Rig()
        for _ in range(9):
            rig.merchant.countersign(rig.tick())
        outs.append(rig.merchant.countersign(rig.tick(t0_shift=t0_shift, extra_service=extra))["merchantUnits"])
    assert outs[0] == outs[1] == outs[2]


def test_clock_skew_beyond_two_seconds_is_refused():
    rig = Rig()
    assert _code(lambda: rig.merchant.countersign(rig.tick(t0_shift=-2.5))) == "clock_skew"


def test_amount_must_match_the_device_units():
    """Within a session. (A channel's FIRST baseline the merchant cannot check — it has
    no chain access — so it accepts it; the gateway's F2 policy checks it against the
    contract's `paid`.)"""
    rig = Rig()
    rig.merchant.countersign(rig.tick())
    req = rig.tick()
    bad = req.model_copy(update={"voucher": req.voucher.model_copy(
        update={"cumulativeAmount": req.voucher.cumulativeAmount + EV.amount(100)})})
    assert _code(lambda: rig.merchant.countersign(bad)) == "amount_mismatch"


def test_serviceRef_must_match_the_fields():
    rig = Rig()
    req = rig.tick()
    bad = req.model_copy(update={"service": {**req.service, "cumulativeUnits": req.service["cumulativeUnits"] + 1}})
    assert _code(lambda: rig.merchant.countersign(bad)) == "serviceRef_mismatch"


# --- F3-H: the merchant starts sessions on its own clock ---------------------------------


def test_gateway_supplied_session_start_is_rejected_at_top_level():
    rig = Rig()
    req = rig.tick()
    client = TestClient(create_app(rig.merchant))
    body = {**req.model_dump(), "sessionStart": T_START - 3600}
    r = client.post("/countersign", json=body)
    assert r.status_code == 422  # extra field forbidden


def test_session_start_inside_service_fields_is_ignored():
    """A start smuggled inside `service` changes nothing: the merchant's session start
    is its own clock at the first request, minus one nominal tick."""
    rig = Rig()
    req = rig.tick(extra_service={"sessionStart": T_START - 3600, "start": 0})
    rig.merchant.countersign(req)
    start = rig.merchant.meter.session_start(CHANNEL, "s1")
    assert start == pytest.approx(rig.mer_clock.t - EV.simulator.tick_seconds)


def test_a_delayed_first_request_only_makes_the_merchant_refuse():
    """A malicious gateway that holds back a session's first request moves the
    merchant's session start later. From the next voucher on, the merchant's window
    is shorter than the device's, the device looks over-reporting, and the merchant
    refuses: a delayed start can cost a payment, never buy an over-signature."""
    rig = Rig()
    rig.merchant.countersign(rig.tick(latency=1.9))  # first request held back 1.9 s
    assert _code(lambda: rig.merchant.countersign(rig.tick(latency=0.05))) == "meter_mismatch"


# --- service surface -------------------------------------------------------------------


def test_only_allowlisted_clients_are_served():
    rig = Rig()
    rig.merchant.config.allowed = ["192.168.32.54"]
    client = TestClient(create_app(rig.merchant))
    assert client.get("/health").status_code == 403
    assert client.post("/countersign", json=rig.tick().model_dump()).status_code == 403


def test_allowlist_accepts_cidr():
    rig = Rig()
    rig.merchant.config.allowed = ["192.168.32.0/24", "testclient"]
    assert TestClient(create_app(rig.merchant)).get("/health").status_code == 200


def test_consent_uses_the_merchants_own_payout_and_refuses_a_request_payout():
    rig = Rig()
    client = TestClient(create_app(rig.merchant))
    dev, gw = Account.create().address, Account.create().address
    r = client.post("/consent", json={"device": dev, "gateway": gw})
    assert r.status_code == 200 and r.json()["payout"] == PAYOUT
    r = client.post("/consent", json={"device": dev, "gateway": gw, "payout": Account.create().address})
    assert r.status_code == 422


def test_health_exposes_no_key():
    rig = Rig()
    body = TestClient(create_app(rig.merchant)).get("/health").text
    assert rig.merchant.config.private_key.removeprefix("0x")[:16] not in body
