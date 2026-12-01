"""v3 F2: service plausibility policy (gateway/policy.py), unit level.

Every voucher here is built the way the device builds it (`profile.amount`,
`profile.service_ref`), so a test that passes a plausible voucher and rejects an
implausible one is testing the policy, not a fixture mismatch.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from gateway.policy import (  # noqa: E402
    AMOUNT_MISMATCH,
    BUDGET_EXCEEDED,
    IMPLAUSIBLE_RATE,
    PROFILE_MISMATCH,
    SERVICE_MISSING,
    SERVICE_REF_MISMATCH,
    STALE_NONCE,
    PolicyRejected,
    ServicePolicy,
)
from shared.profiles import get_profile, load_profiles, profile_from_dict  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
EV = get_profile("ev_charging")
T0 = 1_800_000_000  # device wall clock at the first tick (integer seconds)
G0 = 5_000.0  # gateway receive clock at the first voucher (its own epoch)
TICK_MAX_UNITS = int(EV.max_units_per_second * EV.simulator.tick_seconds)  # one 2 s tick at +jitter


class Dev:
    """Builds vouchers exactly as device/agent.py does: baseline + price(cumulative units)."""

    def __init__(self, profile=EV, baseline=0, session="s1"):
        self.p, self.baseline, self.session = profile, baseline, session
        self.units = 0
        self.nonce = 0

    def new_session(self, session, baseline):
        self.session, self.baseline, self.units = session, baseline, 0

    def voucher(self, add_units, ts, *, amount_delta=0, ref_units=None):
        self.units += add_units
        self.nonce += 1
        fields = {"sessionId": self.session, "cumulativeUnits": self.units, "timestamp": ts}
        ref = self.p.service_ref({**fields, "cumulativeUnits": self.units if ref_units is None else ref_units})
        v = SimpleNamespace(
            channel=CHANNEL, nonce=self.nonce,
            cumulativeAmount=self.baseline + self.p.amount(self.units) + amount_delta, serviceRef=ref,
        )
        return v, fields


def policy(profile=EV, paid=0):
    return ServicePolicy(profile, paid_of=lambda ch: paid)


def code(fn):
    with pytest.raises(PolicyRejected) as exc:
        fn()
    return exc.value.code


# --- positive -----------------------------------------------------------------


def test_plausible_channel_session_is_accepted():
    """200 ticks at the physical maximum (+jitter), 2 s apart on both clocks."""
    pol, dev = policy(), Dev()
    for k in range(200):
        v, f = dev.voucher(TICK_MAX_UNITS, T0 + 2 * k)
        pol.admit(v, f, "ev_charging", G0 + 2.0 * k)


def test_whole_second_device_timestamps_do_not_cause_false_rejections():
    """Device timestamps are truncated to seconds (a 2 s gap can read 1 s); the
    slack must absorb that for an honest device at the maximum rate."""
    pol, dev = policy(), Dev()
    for k in range(100):
        ts = int(T0 + 2 * k + 0.95) - (1 if k % 2 else 0)  # alternately short by a second
        v, f = dev.voucher(TICK_MAX_UNITS, ts)
        pol.admit(v, f, "ev_charging", G0 + 2.0 * k + 0.003)


def test_ev_charging_limit_is_derived_from_the_simulator_jitter():
    """F2-A: headroom comes from the simulator's variation parameter, not a constant."""
    s = EV.simulator
    # F3-G: also the meter gain error, so an honest meter at +noise is never "implausible".
    assert EV.max_units_per_second == pytest.approx(s.power_kw * (1 + s.jitter) * (1 + s.meter_noise) * 1_000_000 / 3600)
    raw = {
        "unit": "mWh", "units_per_display_unit": 1_000_000,
        "price": {"wei": 140_000_000_000_000, "per_units": 1_000_000},
        "service_ref": "session_cumulative_timestamp_v2",
        "simulator": {"kind": "kwh_meter", "power_kw": 50.0, "tick_seconds": 2.0, "jitter": 0.20},
        "max_amount_per_window": None, "first_signer": "buyer",
    }
    wide = profile_from_dict("ev_wide", raw)
    assert wide.max_units_per_second / EV.max_units_per_second == pytest.approx(1.20 / 1.05)
    # A sustained +15% rate: inside a 20% simulator variation, outside a 5% one.
    fast = int(50.0 * 1.15 * 1_000_000 / 3600 * 2)
    pw, dw = ServicePolicy(wide, paid_of=lambda c: 0), Dev(wide)
    pe, de = policy(), Dev()
    for k in range(30):
        v, f = dw.voucher(fast, T0 + 2 * k)
        pw.admit(v, f, "ev_wide", G0 + 2.0 * k)
    with pytest.raises(PolicyRejected):
        for k in range(30):
            v, f = de.voucher(fast, T0 + 2 * k)
            pe.admit(v, f, "ev_charging", G0 + 2.0 * k)


def test_resending_the_held_voucher_with_close_is_accepted():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0)
    pol.admit(v, f, "ev_charging", G0)
    assert pol.admit(v, f, "ev_charging", G0 + 0.5).resubmission


# --- one test per rejection reason ------------------------------------------------


def test_serviceRef_mismatch():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0, ref_units=999)  # hash says 999 units, fields say 1000
    assert code(lambda: pol.admit(v, f, "ev_charging", G0)) == SERVICE_REF_MISMATCH


def test_amount_mismatch():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0, amount_delta=EV.amount(10))  # bills 10 units more than metered
    assert code(lambda: pol.admit(v, f, "ev_charging", G0)) == AMOUNT_MISMATCH


def test_amount_within_one_wei_is_accepted():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0, amount_delta=1)
    pol.admit(v, f, "ev_charging", G0)


def test_implausible_rate():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    v, f = dev.voucher(10 * TICK_MAX_UNITS, T0 + 2)  # ten ticks of energy in one 2 s tick
    assert code(lambda: pol.admit(v, f, "ev_charging", G0 + 2.0)) == IMPLAUSIBLE_RATE


def test_budget_exceeded():
    raw = {
        "unit": "mWh", "units_per_display_unit": 1_000_000,
        "price": {"wei": 140_000_000_000_000, "per_units": 1_000_000},
        "service_ref": "session_cumulative_timestamp_v2",
        "simulator": {"kind": "kwh_meter", "power_kw": 50.0, "tick_seconds": 2.0, "jitter": 0.05},
        "max_amount_per_window": {"window_s": 60, "max_wei": EV.amount(3 * TICK_MAX_UNITS)},
        "first_signer": "buyer",
    }
    budget = profile_from_dict("ev_budget", raw)
    pol, dev = ServicePolicy(budget, paid_of=lambda c: 0), Dev(budget)
    for k in range(3):  # three plausible ticks fill the 60 s budget
        v, f = dev.voucher(TICK_MAX_UNITS, T0 + 2 * k)
        pol.admit(v, f, "ev_budget", G0 + 2.0 * k)
    v, f = dev.voucher(TICK_MAX_UNITS, T0 + 6)
    assert code(lambda: pol.admit(v, f, "ev_budget", G0 + 6.0)) == BUDGET_EXCEEDED
    # The window slides on the gateway clock: after 60 s the budget is free again.
    pol.admit(v, f, "ev_budget", G0 + 61.0)


def test_profile_mismatch_and_missing_service():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0)
    assert code(lambda: pol.admit(v, f, "ev_charging_scaled", G0)) == PROFILE_MISMATCH
    assert code(lambda: pol.admit(v, None, "ev_charging", G0)) == SERVICE_MISSING


def test_same_nonce_with_other_content_is_stale():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0)
    pol.admit(v, f, "ev_charging", G0)
    v2 = SimpleNamespace(**{**vars(v), "cumulativeAmount": v.cumulativeAmount + 5})
    assert code(lambda: pol.admit(v2, f, "ev_charging", G0 + 1)) == STALE_NONCE


# --- the two attacks the author asked for (F2-B) ------------------------------------


def test_forged_far_apart_timestamps_are_rejected():
    """A stolen Pi stamps its vouchers an hour apart and bills an hour of charging
    each time, but sends them 2 s apart. The gateway's own receive time caps the
    elapsed time at min(device delta, gateway delta)."""
    pol, dev = policy(), Dev()
    hour_units = int(EV.max_units_per_second * 3600 * 0.9)  # plausible IF an hour had passed
    v, f = dev.voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    v, f = dev.voucher(hour_units, T0 + 3600)
    assert code(lambda: pol.admit(v, f, "ev_charging", G0 + 2.0)) == IMPLAUSIBLE_RATE


def test_new_session_per_voucher_burst_is_rejected():
    """Each voucher opens a fresh session claiming one maximal tick and they arrive
    back to back. A per-session limit would pass every one; the per-channel limit
    stops the burst once the channel's total exceeds the elapsed time's worth."""
    pol, dev = policy(), Dev()
    accepted = 0
    with pytest.raises(PolicyRejected) as exc:
        for k in range(20):
            dev.new_session(f"burst-{k}", dev.baseline + EV.amount(dev.units))
            v, f = dev.voucher(TICK_MAX_UNITS, T0 + 2 * k)  # device even claims 2 s apart
            pol.admit(v, f, "ev_charging", G0 + 0.01 * k)  # but they arrive 10 ms apart
            accepted += 1
    assert exc.value.code == IMPLAUSIBLE_RATE
    assert accepted <= 2  # one tick + the slack's worth, not 20


def test_stolen_pi_full_deposit_voucher_is_rejected():
    """The B.2 threat: first voucher on the channel claims 100 kWh at once."""
    pol, dev = policy(), Dev()
    v, f = dev.voucher(100 * 1_000_000, T0)
    assert code(lambda: pol.admit(v, f, "ev_charging", G0)) == IMPLAUSIBLE_RATE


def test_new_session_cannot_start_ahead_of_the_channel():
    """A new session's baseline may not exceed what the gateway last accepted."""
    pol, dev = policy(), Dev()
    v, f = dev.voucher(1000, T0)
    pol.admit(v, f, "ev_charging", G0)
    dev.new_session("s2", dev.baseline + EV.amount(dev.units) + EV.amount(500))  # skips ahead
    v, f = dev.voucher(10, T0 + 2)
    assert code(lambda: pol.admit(v, f, "ev_charging", G0 + 2.0)) == AMOUNT_MISMATCH


def test_rejection_leaves_state_untouched():
    pol, dev = policy(), Dev()
    v, f = dev.voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    bad, bf = Dev(), None
    bad.units, bad.nonce = dev.units, dev.nonce
    bv, bf = bad.voucher(50 * TICK_MAX_UNITS, T0 + 2)
    with pytest.raises(PolicyRejected):
        pol.admit(bv, bf, "ev_charging", G0 + 2.0)
    v, f = dev.voucher(TICK_MAX_UNITS, T0 + 2)  # the honest next voucher still passes
    pol.admit(v, f, "ev_charging", G0 + 2.0)


def test_profiles_file_loads_and_every_price_is_at_least_one_wei_per_unit():
    for p in load_profiles().values():
        assert p.amount(1) >= 1


# --- token bucket (F2 fix: idle allowance is capped) ----------------------------------

HOUR = 3600


def _idle_hour(pol, dev):
    """One honest tick, then the channel sits idle for an hour (both clocks agree)."""
    v, f = dev.voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    return T0 + HOUR, G0 + HOUR


def test_idle_then_burst_is_rejected():
    """Idle an hour, then bill 10 minutes of max-rate energy in one voucher. Without a
    cap the hour of idle allowance would cover it; with the 30 s cap it cannot."""
    pol, dev = policy(), Dev()
    ts, g = _idle_hour(pol, dev)
    ten_minutes = int(EV.max_units_per_second * 600)
    v, f = dev.voucher(ten_minutes, ts)
    assert code(lambda: pol.admit(v, f, "ev_charging", g)) == IMPLAUSIBLE_RATE


def test_burst_just_over_the_cap_is_rejected_and_just_under_is_accepted():
    cap = EV.capacity_units
    pol, dev = policy(), Dev()
    ts, g = _idle_hour(pol, dev)
    v, f = dev.voucher(int(cap * 1.02), ts)
    with pytest.raises(PolicyRejected):
        pol.admit(v, f, "ev_charging", g)
    pol2, dev2 = policy(), Dev()
    ts, g = _idle_hour(pol2, dev2)
    v, f = dev2.voucher(int(cap * 0.98), ts)
    pol2.admit(v, f, "ev_charging", g)


def test_honest_max_rate_charging_after_long_idle_is_accepted():
    """After an idle hour the device resumes at the physical maximum for 200 ticks."""
    pol, dev = policy(), Dev()
    ts, g = _idle_hour(pol, dev)
    for k in range(200):
        v, f = dev.voucher(TICK_MAX_UNITS, ts + 2 * k)
        pol.admit(v, f, "ev_charging", g + 2.0 * k)


def test_honest_new_session_after_idle_is_accepted():
    pol, dev = policy(), Dev()
    ts, g = _idle_hour(pol, dev)
    dev.new_session("after-idle", dev.baseline + EV.amount(dev.units))
    for k in range(50):
        v, f = dev.voucher(TICK_MAX_UNITS, ts + 2 * k)
        pol.admit(v, f, "ev_charging", g + 2.0 * k)


def test_burst_capacity_is_a_profile_setting():
    assert EV.burst_capacity_s == 30.0
    assert EV.capacity_units == pytest.approx(EV.max_units_per_second * 30.0)


# --- F3 smoke finding: GET /channel primes `paid`, so the first voucher needs no RPC ----------


def test_primed_paid_spares_the_first_voucher_its_rpc():
    calls = []
    pol = ServicePolicy(EV, paid_of=lambda ch: calls.append(ch) or 0)
    pol.prime(CHANNEL, 0)
    v, f = Dev().voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    assert calls == []


def test_a_stale_prime_falls_back_to_the_rpc(monkeypatch):
    import gateway.policy as gp

    calls = []
    pol = ServicePolicy(EV, paid_of=lambda ch: calls.append(ch) or 0)
    pol.prime(CHANNEL, 0)
    real = gp.time.monotonic
    monkeypatch.setattr(gp.time, "monotonic", lambda: real() + gp.PRIME_TTL_S + 1)
    v, f = Dev().voucher(TICK_MAX_UNITS, T0)
    pol.admit(v, f, "ev_charging", G0)
    assert calls == [CHANNEL]
