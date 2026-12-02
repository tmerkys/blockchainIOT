"""v3.1 G4 P3 "attestor agrees": the attestor's rate switch (MERCHANT_RATE_SWITCH=1).

The switch says the service on one channel REALLY runs at factor x the profile's nominal rate
(vehicle at 160 km/h, edge server serving 2 req/s), so the attestor's own meter agrees with a
device at that rate and only the gateway's rate limit / budget can refuse. It exists only on
instances started with the flag (PC-local, throwaway keys); an instance without it has no
/rate route and its meter is unchanged. Refused on a seller-first profile.
"""

import sys
from pathlib import Path

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from merchant.service import Merchant, MerchantConfig, create_app  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
OTHER = "0x00000000000000000000000000000000000000AC"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t=1_800_000_001.0):
        self.t = t

    def __call__(self):
        return self.t


def merchant(switch: bool, profile: str = "toll_scaled"):
    clock = Clock()
    m = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                verifying_contract=CONTRACT, profile_id=profile, allowed=["testclient"],
                                rate_switch=switch, gain_seed=1), clock=clock)
    return m, clock


def test_an_instance_without_the_switch_has_no_rate_route():
    m, _ = merchant(False)
    c = TestClient(create_app(m))
    assert c.post("/rate", json={"channel": CHANNEL, "factor": 2.0}).status_code in (404, 405)
    assert "rateSwitch" not in c.get("/health").json()


def test_the_switch_is_refused_on_a_seller_first_profile():
    with pytest.raises(SystemExit):
        merchant(True, profile="sensor_data_scaled")


@pytest.mark.parametrize("profile,factor", [("toll_scaled", 160 / 90), ("agent_compute_scaled", 4.0),
                                            ("agent_compute_scaled", 1.8)])
def test_the_factor_scales_only_that_channels_meter(profile, factor):
    m, clock = merchant(True, profile)
    c = TestClient(create_app(m))
    assert c.get("/health").json()["rateSwitch"] is True
    r = c.post("/rate", json={"channel": CHANNEL, "factor": factor})
    assert r.status_code == 200, r.text
    for ch in (CHANNEL, OTHER):
        m.meter.reading(ch, "s1")
    clock.t += 120.0
    fast, nominal = m.meter.reading(CHANNEL, "s1"), m.meter.reading(OTHER, "s1")
    rate = m.profile.charger().energy_units(0.0, 1.0)
    assert fast >= int(factor * rate * 120 * 0.97) and nominal <= int(rate * 125 * 1.03)
    assert fast > nominal * factor * 0.9


def test_a_bad_factor_is_refused():
    m, _ = merchant(True)
    c = TestClient(create_app(m))
    assert c.post("/rate", json={"channel": CHANNEL, "factor": 50}).status_code == 422
    assert c.post("/rate", json={"channel": CHANNEL, "factor": 2, "x": 1}).status_code == 422


@pytest.mark.parametrize("profile,factor", [("agent_compute_scaled", 4.0), ("agent_compute_scaled", 1.8),
                                            ("toll_scaled", 160 / 90)])
def test_a_new_session_window_is_one_tick_of_the_actual_service(profile, factor):
    """The device's first voucher covers one of ITS ticks (nominal tick / factor), so the agreeing
    attestor must not read more than ~1 unit for it: at factor 4 a nominal 2 s window would read 4
    requests against the device's 1 and refuse (`abs` check; P3 sizing, ai_errors #45)."""
    m, _ = merchant(True, profile)
    m.meter.set_factor(CHANNEL, factor)
    first = m.meter.reading(CHANNEL, "s1")
    assert first <= 1.0 + m.profile.meter_timing_allowance_units
    nominal, _ = merchant(False, profile)
    assert nominal.meter.reading(OTHER, "s1") == pytest.approx(
        nominal.profile.charger().energy_units(0.0, nominal.profile.simulator.tick_seconds), rel=0.05, abs=1.0)
