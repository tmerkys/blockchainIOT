"""v3.1 G1: the toll on-board unit (device side) and the unchanged ev_charging wire."""

import sys
from pathlib import Path

import pytest
from eth_account import Account

_HERE = Path(__file__).resolve().parent
for p in (str(_HERE), str(_HERE.parent / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for  # noqa: E402
from profiles import get_profile  # noqa: E402
from profiles import PROFILES_FILE, profile_from_dict  # noqa: E402
from sensor import KwhMeter, SegmentCounter, service_ref  # noqa: E402

import json  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
TOLL, EV = get_profile("toll"), get_profile("ev_charging")


class Clock:
    """Simulated wall clock; `sleep` advances it (the OBU waits for the next boundary)."""

    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _counter(profile=TOLL, seed=4, clock=None):
    m = KwhMeter.from_profile(profile, seed=seed)
    assert isinstance(m, SegmentCounter)
    clock = clock or Clock()
    m.time_fn, m.sleep_fn = clock, clock.sleep
    return m, clock


def _toll_at(kmh, *, noise=None):
    """The toll profile with the simulated vehicle driving at `kmh` (nominal speed of the
    shared road model; device and operator both read it). TEST VARIANT: the 125 km/h one
    needs a limit above 130 km/h only because ±5 % speed variation x 1.02 gain exceeds it;
    this test is about the counter, not the gateway's limit."""
    raw = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))["toll"]
    raw["simulator"] = {**raw["simulator"], "speed_kmh": float(kmh)}
    if noise is not None:
        raw["simulator"]["meter_noise"] = noise
    raw["max_units_per_second"] = max(raw["max_units_per_second"], 140 / 3.6 / 100)
    return profile_from_dict(f"toll_{kmh}kmh_test", raw)


def _agent(profile):
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=84532, profile=profile)
    return DeviceAgent(account=Account.create(), config=cfg, transport=LoggingTransport(stream=None)), cfg


def test_toll_counter_ticks_once_per_segment_boundary():
    m, clock = _counter()
    m.start_session("trip")
    t_prev = clock.t
    for k in range(1, 101):
        ev = m.tick()
        assert ev.cumulative_mwh == k and ev.energy_mwh == 1  # one boundary per tick
        assert 3.5 < clock.t - t_prev < 4.5  # ~4 s per 100 m at 90 km/h (±5 % speed, ±2 % gain)
        t_prev = clock.t
    assert ev.cumulative_mwh == 100


def test_a_late_poll_reports_every_boundary_crossed_since():
    """If the OBU is busy for 10 s, the next tick reports all segments passed (floor)."""
    m, clock = _counter()
    m.start_session("trip")
    m.tick()
    clock.t += 10.0
    ev = m.tick()
    assert ev.cumulative_mwh == int(m.odometer(clock.t)) and ev.energy_mwh >= 2


@pytest.mark.parametrize("kmh", [70, 90, 125])
def test_thirty_minute_trip_stays_within_one_segment_of_the_true_count(kmh):
    """Author's G1 review: tick = segment passed, no systematic drift at any speed.

    (a) Counter error OFF (meter_noise 0): the count equals floor(true distance) at every
    tick, so it is within 1 segment of the true count and the gap does not grow.
    (b) Counter error ON (±2 %): the count equals floor(true x (1 + gain)) at every tick:
    the only difference from the true count is the counter's own gain error, which is
    proportional by design (covered by the operator's 4.4 % tolerance), plus < 1 segment."""
    for noise, seed in [(0.0, 1), (None, 2), (None, 3)]:
        p = _toll_at(kmh, noise=noise)
        m, clock = _counter(p, seed=seed)
        m.start_session("trip")
        start, gaps, model, t_prev, true = clock.t, [], p.charger(), clock.t, 0.0
        while clock.t - start < 30 * 60:
            ev = m.tick()
            true += model.energy_units(t_prev, clock.t)  # true distance in segments, incremental
            t_prev = clock.t
            assert ev.cumulative_mwh == int(true * (1 + m.gain)) or abs(ev.cumulative_mwh - true * (1 + m.gain)) < 1e-6
            gaps.append(true - ev.cumulative_mwh)
        if noise == 0.0:
            assert all(-1e-6 <= g < 1 for g in gaps)  # float accumulation ~1e-8  # within 1 of the true count, never growing
        expected = kmh * 0.5 * 10  # segments in 30 min at the nominal speed
        assert abs(ev.cumulative_mwh - expected) <= 0.025 * expected + 1


@pytest.mark.parametrize("kmh", [70, 90, 125])
def test_honest_gap_to_the_operator_is_at_most_one_segment_without_counter_error(kmh):
    """With both counters' gain error off, the OBU and the operator (own clock, request
    latency 50 ms, window from its first request minus one nominal segment) differ by at
    most 1 segment over a 30-minute trip, and the gap does not grow."""
    from eth_account import Account as A
    sys.path.insert(0, str(_HERE.parent))
    from merchant.service import CountersignRequest, Merchant, MerchantConfig

    p = _toll_at(kmh, noise=0.0)
    m, clock = _counter(p, seed=1)
    mclock = Clock(clock.t)
    merchant = Merchant(MerchantConfig(private_key=A.create().key.hex(), payout="0x" + "ee" * 20, chain_id=84532,
                                       verifying_contract=CONTRACT, profile_id=p.id, allowed=["x"], gain_seed=1),
                        clock=mclock, profile=p)
    m.start_session("trip")
    start, gaps, nonce = clock.t, [], 0
    while clock.t - start < 30 * 60:
        ev = m.tick()
        nonce += 1
        units = ev.cumulative_mwh
        fields = {"sessionId": "trip", "cumulativeUnits": units, "timestamp": ev.timestamp, "segmentId": units}
        mclock.t = clock.t + 0.05
        out = merchant.countersign(CountersignRequest(
            voucher={"channel": CHANNEL, "nonce": nonce, "cumulativeAmount": p.amount(units),
                     "serviceRef": "0x" + p.service_ref(fields).hex(), "deadline": ev.timestamp + 300},
            profile=p.id, service=fields, t0=clock.t))
        gaps.append(out["deviceUnits"] - out["merchantUnits"])
    assert max(abs(g) for g in gaps) <= 1
    assert max(abs(g) for g in gaps[-100:]) <= 1  # not growing at the end of the trip


def test_toll_voucher_prices_per_segment_and_carries_the_segment_id():
    agent, cfg = _agent(TOLL)
    meter = meter_for(cfg, power_kw=None, tick_seconds=None, seed=1)
    assert (meter.power_kw, meter.tick_seconds) == (90.0, 4.0)  # speed km/h, one 100 m segment
    clock = Clock()
    meter.time_fn, meter.sleep_fn = clock, clock.sleep
    meter.start_session("trip")
    signed = agent.handle_event(meter.tick())
    wire = signed.to_wire()
    units = wire["service"]["cumulativeUnits"]
    assert wire["profile"] == "toll" and wire["service"]["segmentId"] == units
    assert signed.voucher.cumulativeAmount == units * 4_000_000_000_000
    assert signed.voucher.serviceRef == TOLL.service_ref(wire["service"])


def test_ev_charging_wire_is_unchanged():
    """ev_charging keeps the v3 wire byte-for-byte: no new service keys, v2 serviceRef."""
    agent, cfg = _agent(EV)
    meter = meter_for(cfg, power_kw=50.0, tick_seconds=2.0, seed=1)  # explicit flags still accepted
    meter.start_session("s")
    signed = agent.handle_event(meter.tick())
    svc = signed.to_wire()["service"]
    assert set(svc) == {"sessionId", "sequence", "energyUnits", "cumulativeUnits", "timestamp",
                        "energyMwh", "cumulativeMwh"}
    assert signed.voucher.serviceRef == service_ref(svc["sessionId"], svc["cumulativeUnits"], svc["timestamp"])
    assert signed.voucher.cumulativeAmount == svc["cumulativeUnits"] * EV.price_wei // 1_000_000


def test_meter_flags_that_disagree_with_the_toll_profile_are_refused():
    _, cfg = _agent(TOLL)
    with pytest.raises(SystemExit, match="disagree"):
        meter_for(cfg, power_kw=50.0, tick_seconds=2.0, seed=1)
