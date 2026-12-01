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


# --- collusion residual (author's question, F3-G): per session or per voucher? -----------

from merchant.meter import MerchantMeter  # noqa: E402

SKEW = 2.0


def SHADOW_KW(c):
    # The merchant's rule: a new session's window starts no earlier than its last request.
    return {"not_before": c.last_seen if c.new else None}


class Colluders:
    """Device + gateway colluding against the funder. The gateway delays every request
    by just under the clock-skew limit (which stretches the merchant's window), and
    the device claims the MOST the merchant will countersign each time. A shadow
    meter (same seed, same clock) tells them the merchant's exact reading. Truth is
    the charger model over the device's real time, with no gain."""

    def __init__(self, delay=1.9, gain_seed=7):
        self.clock = Clock(T_START)
        self.merchant = Merchant(_config(gain_seed=gain_seed), clock=self.clock)
        self.shadow = MerchantMeter(EV, clock=self.clock, seed=gain_seed)
        self.charger = EV.charger()
        self.delay = delay
        self.nonce = 0
        self.amount = 0  # channel cumulative amount
        self.truth = 0.0  # true energy delivered over the device's real time
        self.t = T_START
        self.session = None
        self.session_units = 0
        self.session_baseline = 0
        # what the colluders know of the merchant's channel-level state (they can
        # reproduce it exactly: same model, seed and clock)
        self.closed_dev, self.closed_mer = 0, 0.0
        self.last_dev, self.last_mer, self.last_seen = 0, 0.0, None
        self.new = False

    def voucher(self, dt, *, new_session=None):
        t_prev, self.t = self.t, self.t + dt
        self.new = new_session is not None and self.session is not None
        if new_session is not None:
            self.session, self.session_units, self.session_baseline = new_session, 0, self.amount
            self.truth += self.charger.energy_units(self.t - EV.simulator.tick_seconds, self.t) \
                if self.nonce == 0 else self.charger.energy_units(t_prev, self.t)
        else:
            self.truth += self.charger.energy_units(t_prev, self.t)
        self.clock.t = self.t + self.delay  # the gateway holds the request back
        closed_dev = self.closed_dev + (self.last_dev if self.new else 0)
        closed_mer = self.closed_mer + (self.last_mer if self.new else 0.0)
        u_m = self.shadow.reading(CHANNEL, self.session, **SHADOW_KW(self))
        # the most the merchant will accept, at channel level
        greedy = int((closed_mer + u_m) * (1 + EV.meter_tolerance) + EV.meter_timing_allowance_units) - 2 - closed_dev
        units = max(greedy, self.session_units + 1)
        self.nonce += 1
        fields = {"sessionId": self.session, "cumulativeUnits": units, "timestamp": int(self.t)}
        amount = self.session_baseline + EV.amount(units)
        req = CountersignRequest(
            voucher={"channel": CHANNEL, "nonce": self.nonce, "cumulativeAmount": amount,
                     "serviceRef": "0x" + EV.service_ref(fields).hex(), "deadline": int(self.t) + 300},
            profile="ev_charging", service=fields, t0=self.t,
        )
        try:
            self.merchant.countersign(req)
        except MerchantRefused:
            return False
        self.session_units, self.amount = units, amount
        self.closed_dev, self.closed_mer = closed_dev, closed_mer
        self.last_dev, self.last_mer, self.last_seen = units, u_m, self.clock.t
        return True

    def overclaim_units(self):
        return self.amount * EV.price_per_units / EV.price_wei - self.truth


def _bound(truth):
    # absolute: the skew window + the timing allowance, ONCE; relative: tolerance + meter gain
    absolute = (SKEW + EV.merchant_timing_allowance_s) * EV.max_units_per_second
    relative = (EV.meter_tolerance + EV.simulator.meter_noise) * truth
    return absolute + relative


def test_collusion_over_claim_is_bounded_per_session_not_per_voucher():
    """Author's required test: a long session (150 vouchers) under collusion. If the
    over-claim accumulated per voucher it would reach ~150 x 1.9 s of energy (~4 kWh);
    it must stay within the 2 s + allowance bound once, plus the relative tolerance."""
    c = Colluders()
    assert c.voucher(2.0, new_session="s1")
    for _ in range(149):
        assert c.voucher(2.0)  # the colluders' greedy claim is accepted every time
    assert c.overclaim_units() <= _bound(c.truth), (c.overclaim_units(), _bound(c.truth))
    assert c.overclaim_units() < 0.1 * 150 * 1.9 * EV.max_units_per_second  # nowhere near per-voucher


def test_collusion_with_a_new_session_per_voucher_is_bounded_too():
    """The same colluders, but every voucher opens a new session and they come 0.2 s
    apart. A merchant that started each session at "now - one tick" and gave each its
    own allowance would let the over-claim grow with every voucher."""
    c = Colluders()
    accepted = 0
    for k in range(150):
        accepted += c.voucher(0.2, new_session=f"burst-{k}")
    assert accepted == 150  # not simply refused: every greedy claim lands...
    assert c.overclaim_units() <= _bound(c.truth), (accepted, c.overclaim_units(), _bound(c.truth))  # ...bounded


def test_honest_new_sessions_after_real_gaps_are_countersigned():
    """Back-to-back real charging sessions on one channel (with idle gaps) still work."""
    rig = Rig()
    for _ in range(20):
        rig.merchant.countersign(rig.tick())
    for k in range(3):
        rig.dev_clock.t += 600  # car unplugged for 10 minutes
        rig.meter.start_session(f"later-{k}")
        baseline = rig.merchant._chans[CHANNEL].last_amount
        for _ in range(15):
            rig.dev_clock.t += 2.0
            ev = rig.meter.tick()
            rig.nonce += 1
            units = ev.cumulative_mwh
            fields = {"sessionId": ev.session_id, "cumulativeUnits": units, "timestamp": ev.timestamp}
            req = CountersignRequest(
                voucher={"channel": CHANNEL, "nonce": rig.nonce, "cumulativeAmount": baseline + EV.amount(units),
                         "serviceRef": "0x" + EV.service_ref(fields).hex(), "deadline": int(rig.dev_clock.t) + 300},
                profile="ev_charging", service=fields, t0=rig.dev_clock.t,
            )
            rig.mer_clock.t = rig.dev_clock.t + 0.05
            rig.merchant.countersign(req)


# --- startup check: the allowlist must be real IPs/CIDRs (author, after a placeholder slipped in) ---


def _env(allowed):
    return {"MERCHANT_PRIVATE_KEY": Account.create().key.hex(), "MERCHANT_PAYOUT_ADDRESS": PAYOUT,
            "MERCHANT_CHAIN_ID": "84532", "MERCHANT_VERIFYING_CONTRACT": CONTRACT, "MERCHANT_ALLOWED_IPS": allowed}


@pytest.mark.parametrize("bad", ["<gateway-ip>", "192.168.32.54,gateway-pc", "192.168.300.1", "10.0.0.0/33"])
def test_service_refuses_to_start_on_an_invalid_allowlist_entry(bad):
    with pytest.raises(SystemExit, match="MERCHANT_ALLOWED_IPS entry"):
        MerchantConfig.from_env(_env(bad))


@pytest.mark.parametrize("good", ["192.168.32.54", "192.168.32.0/24", "192.168.32.54, 10.0.0.0/8", "::1"])
def test_valid_allowlists_load(good):
    assert MerchantConfig.from_env(_env(good)).allowed
