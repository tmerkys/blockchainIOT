"""v3 F2-D/E: wall-clock meter with remainder carry, >= 1 wei per voucher, v2 serviceRef compat."""

import math
import sys
from pathlib import Path

from eth_account import Account

_SHARED = str(Path(__file__).resolve().parent.parent / "shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)

from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for  # noqa: E402
from profiles import get_profile  # noqa: E402
from sensor import KwhMeter, service_ref  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"


def _agent(profile_id="ev_charging_scaled"):
    config = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=84532,
                         profile=get_profile(profile_id))
    return DeviceAgent(account=Account.create(), config=config, transport=LoggingTransport(stream=None))


def test_no_gap_run_never_stalls_cumulative_amount():
    """F2-D: back-to-back ticks (microseconds of energy each) must still raise the
    amount by >= 1 wei every voucher, or the contract rejects 'not monotonic'."""
    agent = _agent()
    meter = meter_for(agent.config, power_kw=50.0, tick_seconds=2.0, seed=7)
    meter.start_session()
    last = 0
    for _ in range(2000):  # as fast as the loop runs: real elapsed ~microseconds
        v = agent.build_voucher(meter.tick())
        assert v.cumulativeAmount >= last + 1
        agent.cumulative_amount = last = v.cumulativeAmount
        agent.nonce += 1


def test_remainder_is_carried_not_lost_or_inflated():
    """10,000 ticks of 0.1 ms: exact energy 13,888.9 mWh. Per-tick rounding (v2)
    would bill 10,000 x 1 mWh; the carry bills floor(exact) once the exact total
    is ahead of the one-unit floor."""
    meter = KwhMeter(power_kw=50.0, tick_seconds=2.0, jitter=0.0, clock="wall")
    meter.start_session("carry")
    for _ in range(10_000):
        meter.tick(elapsed_seconds=1e-4)
    exact = 50.0 * (10_000 * 1e-4) / 3600 * 1_000_000
    assert meter.cumulative_mwh == math.floor(exact)


def test_wall_clock_bills_real_elapsed_time():
    meter = KwhMeter(power_kw=50.0, tick_seconds=2.0, jitter=0.0, clock="wall")
    meter.start_session("wall")
    first = meter.tick()  # first tick of a session: nominal 2 s, floored (remainder carried)
    assert first.energy_mwh == math.floor(50.0 * 2 / 3600 * 1_000_000)
    second = meter.tick(elapsed_seconds=0.5)
    assert abs(second.energy_mwh - 50.0 * 0.5 / 3600 * 1_000_000) <= 1


def test_nominal_mode_is_unchanged_from_v2():
    a = KwhMeter(power_kw=50.0, tick_seconds=2.0, seed=3)
    b = KwhMeter(power_kw=50.0, tick_seconds=2.0, seed=3, clock="nominal")
    a.start_session("x")
    b.start_session("x")
    assert [a.tick().energy_mwh for _ in range(50)] == [b.tick().energy_mwh for _ in range(50)]


def test_ev_charging_profile_reproduces_the_v2_serviceRef():
    """F2 compatibility: the profile's serviceRef equals device/sensor.service_ref."""
    p = get_profile("ev_charging")
    for session, units, ts in [("abc", 27_778, 1_800_000_000), ("s" * 64, 1, 0), ("x", 10**12, 2**40)]:
        assert p.service_ref({"sessionId": session, "cumulativeUnits": units, "timestamp": ts}) == \
            service_ref(session, units, ts)


def test_profile_and_service_fields_go_on_the_wire():
    agent = _agent("ev_charging")
    meter = meter_for(agent.config, power_kw=50.0, tick_seconds=2.0, seed=1)
    meter.start_session("wire")
    wire = agent.handle_event(meter.tick()).to_wire()
    assert wire["profile"] == "ev_charging"
    assert {"sessionId", "cumulativeUnits", "timestamp"} <= set(wire["service"])


def test_meter_flags_must_agree_with_the_profile():
    import pytest

    agent = _agent("ev_charging")
    with pytest.raises(SystemExit, match="disagree with profile"):
        meter_for(agent.config, power_kw=22.0, tick_seconds=2.0, seed=1)
