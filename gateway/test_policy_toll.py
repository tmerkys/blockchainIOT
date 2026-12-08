"""v3.1 G1: the gateway's F2 policy with the `toll` profile (unit level).

Same policy code as ev_charging; only the profile differs. The limit is 130 km/h over
100 m segments (0.3611 segments/s), set directly in the profile, with the same token
bucket (30 s capacity, refilled by min(device Δt, gateway Δt)).

**Burst, stated plainly:** the bucket lets a speeding vehicle keep paying for a while
before `implausible_rate`. A fresh channel starts with slack_s = tick + 1 s = 5 s of
130 km/h (1.81 segments), a channel that idled starts full (30 s, 10.8 segments), and
a vehicle at v > 130 km/h drains it at (v − 130) km/h. The tests below measure that
time instead of claiming an immediate rejection. The one test with a smaller bucket is
labelled UNIT-TEST-ONLY BUCKET; the live profile keeps 30 s.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from gateway.policy import IMPLAUSIBLE_RATE, SERVICE_REF_MISMATCH, PolicyRejected, ServicePolicy  # noqa: E402
from shared.profiles import get_profile, load_profiles, profile_from_dict, PROFILES_FILE  # noqa: E402

import json  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
TOLL = get_profile("toll")
T0 = 1_800_000_000.0  # device wall clock at the session start
G0 = 5_000.0  # gateway clock (own epoch)
LATENCY = 0.05  # device t0 -> gateway t2


def segments_per_s(kmh: float) -> float:
    return kmh / 3.6 / TOLL.simulator.segment_m


class Obu:
    """Builds vouchers as device/agent.py does for toll: one per segment passed."""

    def __init__(self, profile=TOLL, session="trip-1"):
        self.p, self.session, self.units, self.nonce = profile, session, 0, 0

    def voucher(self, add_units, ts, *, segment_id=None, ref_units=None):
        self.units += add_units
        self.nonce += 1
        fields = {"sessionId": self.session, "cumulativeUnits": self.units, "timestamp": int(ts),
                  "segmentId": self.units if segment_id is None else segment_id}
        ref_fields = {**fields, "segmentId": fields["cumulativeUnits"]} if ref_units is None else \
            {**fields, "cumulativeUnits": ref_units, "segmentId": ref_units}
        v = SimpleNamespace(channel=CHANNEL, nonce=self.nonce, cumulativeAmount=self.p.amount(self.units),
                            serviceRef=self.p.service_ref(ref_fields))
        return v, fields


def drive(kmh: float, duration_s: float, *, profile=TOLL, idle_first_s: float = 0.0):
    """One voucher per segment at `kmh`. Returns (seconds driven when refused or None, vouchers accepted).
    With `idle_first_s`, one voucher is sent, then the channel idles (bucket refills), then the trip."""
    pol, obu = ServicePolicy(profile, paid_of=lambda ch: 0), Obu(profile)
    dt = 1 / segments_per_s(kmh)
    start = 0.0
    if idle_first_s:
        v, f = obu.voucher(1, T0)
        pol.admit(v, f, profile.id, G0 + LATENCY)
        start = idle_first_s
    t, accepted = 0.0, 0
    while t < duration_s:
        t += dt
        dev = T0 + start + t
        v, f = obu.voucher(1, dev)
        try:
            pol.admit(v, f, profile.id, G0 + start + t + LATENCY)
        except PolicyRejected as exc:
            assert exc.code == IMPLAUSIBLE_RATE
            return t, accepted
        accepted += 1
    return None, accepted


# --- profile ---------------------------------------------------------------------------


def test_toll_profile_values_are_what_the_spec_says():
    s = TOLL.simulator
    assert (s.kind, s.rate_per_hour, s.segment_m, s.tick_seconds) == ("segment_counter", 90.0, 100.0, 4.0)
    assert TOLL.max_units_per_second == pytest.approx(segments_per_s(130))  # set directly: 130 km/h
    assert TOLL.burst_capacity_s == 30.0 and TOLL.capacity_units == pytest.approx(30 * segments_per_s(130))
    assert TOLL.meter_timing_allowance_units == 1.0  # whole units, >= 1
    assert TOLL.counter


def _toll_raw(**over):
    raw = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))["toll"]
    raw.update(over)
    return raw


def test_a_limit_below_what_an_honest_vehicle_reports_is_refused_at_load():
    # honest max: 90 km/h x 1.05 speed variation x 1.02 counter gain = 96.4 km/h
    with pytest.raises(ValueError, match="below what an honest device"):
        profile_from_dict("toll_bad", _toll_raw(max_units_per_second=segments_per_s(95)))
    profile_from_dict("toll_ok", _toll_raw(max_units_per_second=segments_per_s(97)))


@pytest.mark.parametrize("bad", [0, 0.5, 1.5, -1])
def test_merchant_allowance_must_be_whole_units_at_least_one(bad):
    with pytest.raises(ValueError, match="whole number >= 1"):
        profile_from_dict("toll_bad", _toll_raw(merchant_allowance_units=bad))


def test_non_kwh_kinds_must_set_limit_and_allowance_directly():
    raw = _toll_raw()
    del raw["max_units_per_second"]
    with pytest.raises(ValueError, match="set directly"):
        profile_from_dict("toll_bad", raw)


def test_existing_profiles_still_load_unchanged():
    ps = load_profiles()
    assert {"ev_charging", "ev_charging_scaled", "toll"} <= set(ps)
    ev = ps["ev_charging"]
    assert ev.max_units_per_second == pytest.approx(50 * 1.05 * 1.005 * 1e6 / 3600)
    assert ev.meter_timing_allowance_units == pytest.approx(ev.max_units_per_second * 0.25)
    assert not ev.counter and ev.service_extras(123) == {}


# --- plausible voucher passes ------------------------------------------------------------


@pytest.mark.parametrize("kmh", [90, 120, 125])
def test_plausible_trip_is_accepted(kmh):
    """30 minutes at or under the limit: never refused."""
    refused_at, accepted = drive(kmh, 30 * 60)
    assert refused_at is None and accepted > 0


# --- speed above the limit -> implausible_rate (after the bucket empties) ------------------


def test_speeding_on_a_fresh_channel_is_refused_once_the_slack_is_spent():
    """160 km/h from a fresh channel: the 5 s starting slack (1.81 segments) drains at
    30 km/h of excess, so refusal comes after seconds, not on the first voucher."""
    refused_at, accepted = drive(160, 600)
    assert refused_at is not None and accepted >= 1
    assert 5 <= refused_at <= 30, refused_at


def test_speeding_after_idle_is_refused_once_the_full_bucket_is_spent():
    """The channel idled 10 minutes, so the bucket is full (30 s of 130 km/h = 10.8
    segments). At 160 km/h it drains at 30 km/h of excess: roughly a minute and a half
    of speeding is paid before implausible_rate. This is the burst the design allows."""
    refused_at, accepted = drive(160, 900, idle_first_s=600)
    assert refused_at is not None
    assert 60 <= refused_at <= 150, refused_at


def test_slightly_over_the_limit_is_refused_eventually():
    refused_at, _ = drive(135, 3600, idle_first_s=600)
    assert refused_at is not None and refused_at > 150  # slow drain: 5 km/h of excess


def test_unit_test_only_bucket_refuses_speeding_sooner():
    """UNIT-TEST-ONLY BUCKET: burst_capacity_s = 5 s (= slack_s), NOT the live profile.
    Shows the bucket size is what sets the delay; the live trials keep 30 s."""
    small = profile_from_dict("toll_unit_test_only_bucket", _toll_raw(burst_capacity_s=5.0))
    full, _ = drive(160, 900, idle_first_s=600)
    short, _ = drive(160, 900, profile=small, idle_first_s=600)
    assert short is not None and full is not None and short < full / 2


def test_forged_far_apart_timestamps_do_not_buy_speed():
    """A stolen OBU stamps each voucher 4 s apart while sending them 1 s apart: the
    gateway's own clock (min of the two) still refuses."""
    pol, obu = ServicePolicy(TOLL, paid_of=lambda ch: 0), Obu()
    with pytest.raises(PolicyRejected) as exc:
        for k in range(200):
            v, f = obu.voucher(1, T0 + 4 * k)
            pol.admit(v, f, "toll", G0 + 1.0 * k)
    assert exc.value.code == IMPLAUSIBLE_RATE


# --- serviceRef mismatch ------------------------------------------------------------------


def test_serviceRef_mismatch_when_the_hash_covers_other_segments():
    pol, obu = ServicePolicy(TOLL, paid_of=lambda ch: 0), Obu()
    v, f = obu.voucher(1, T0, ref_units=2)
    with pytest.raises(PolicyRejected) as exc:
        pol.admit(v, f, "toll", G0)
    assert exc.value.code == SERVICE_REF_MISMATCH


def test_segment_id_must_be_the_cumulative_count():
    pol, obu = ServicePolicy(TOLL, paid_of=lambda ch: 0), Obu()
    v, f = obu.voucher(1, T0, segment_id=7)  # plaintext names segment 7, count is 1
    with pytest.raises(PolicyRejected) as exc:
        pol.admit(v, f, "toll", G0)
    assert exc.value.code == SERVICE_REF_MISMATCH


def test_missing_segment_id_does_not_hash():
    pol, obu = ServicePolicy(TOLL, paid_of=lambda ch: 0), Obu()
    v, f = obu.voucher(1, T0)
    del f["segmentId"]
    with pytest.raises(PolicyRejected) as exc:
        pol.admit(v, f, "toll", G0)
    assert exc.value.code == SERVICE_REF_MISMATCH


def test_an_ev_voucher_is_refused_by_a_toll_gateway():
    pol = ServicePolicy(TOLL, paid_of=lambda ch: 0)
    v, f = Obu().voucher(1, T0)
    with pytest.raises(PolicyRejected) as exc:
        pol.admit(v, f, "ev_charging", G0)
    assert exc.value.code == "profile_mismatch"


def test_toll_scaled_differs_from_toll_only_in_price_and_says_scaled():
    """toll_scaled (G4 testnet runs): 'scaled' in the id, which every runner CSV row records
    in its `profile` column; price toll / 100; every limit and the simulator identical."""
    import dataclasses
    scaled = get_profile("toll_scaled")
    assert "scaled" in scaled.id and scaled.price_wei * 100 == TOLL.price_wei
    a, b = dataclasses.asdict(TOLL), dataclasses.asdict(scaled)
    assert {k for k in a if a[k] != b[k]} == {"id", "price_wei"}
