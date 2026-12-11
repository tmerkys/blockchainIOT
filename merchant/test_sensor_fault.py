"""v3.1 G4 decision D2: the dishonest sensor (`iotpay-merchant@sensorfault`) and the honest one.

The fault switch exists ONLY on a merchant started with MERCHANT_SENSOR_FAULT=1: the honest
sensor has no /fault route, no fault state, and its offers are unchanged. On the fault
instance every offer says which fault (or "none") produced it, and the buyer's own checks
refuse each fault: wrong_key -> bad_sensor_signature, overcount -> count_mismatch. `fast`
skips the sampling wait (over-rate; the gateway's rate limit is what refuses it).
"""

import sys
from pathlib import Path

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "shared"), str(_ROOT / "device")):
    if p not in sys.path:
        sys.path.insert(0, p)

from merchant.sensor import FaultIn, OfferRequest, SellerRefused  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

PROFILE = "sensor_data_scaled"
CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t=1_800_000_001.0):
        self.t, self.slept = t, 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.slept += s


def merchant(fault: bool, profile: str = PROFILE, clock=None):
    clock = clock or Clock()
    m = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                verifying_contract=CONTRACT, profile_id=profile, allowed=["testclient"],
                                sensor_fault=fault), clock=clock)
    if m.seller is not None:
        m.seller._sleep = clock.sleep
    return m, clock


def buyer_for(m):
    from agent import AgentConfig
    from buyer import SensorBuyer

    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=84532, profile=get_profile(PROFILE))
    b = SensorBuyer(account=Account.create(), config=cfg, sensor_address=m.address, clock=m.seller._clock)
    b.start_session("s1")
    return b


def offer_for(m, b, accepted=None):
    r = b.offer_request()
    return m.seller.offer(OfferRequest(**r, lastAccepted=None if accepted is None else
                                       {"nonce": accepted[0], "cumulativeAmount": accepted[1]}))


def test_honest_sensor_has_no_fault_route_and_unchanged_offers():
    m, _ = merchant(False)
    c = TestClient(create_app(m))
    r = c.post("/fault", json={"channel": CHANNEL, "mode": "fast"})
    assert r.status_code in (404, 405)
    assert "sensorFault" not in c.get("/health").json()
    o = offer_for(m, buyer_for(m))
    assert "sensorFault" not in o
    with pytest.raises(SellerRefused) as exc:
        m.seller.set_fault(FaultIn(channel=CHANNEL, mode="fast"))
    assert exc.value.code == "no_fault_switch"


def test_the_fault_switch_is_refused_on_a_buyer_first_merchant():
    with pytest.raises(SystemExit):
        merchant(True, profile="agent_compute_scaled")


def test_fault_instance_records_the_fault_in_every_offer_and_health():
    m, _ = merchant(True)
    c = TestClient(create_app(m))
    assert c.get("/health").json()["sensorFault"] is True
    b = buyer_for(m)
    assert offer_for(m, b)["sensorFault"] == "none"  # a channel without a fault set
    r = c.post("/fault", json={"channel": CHANNEL, "mode": "nonsense"})
    assert r.status_code == 422
    assert "bad_fault" in r.text  # read from the JSON body (it was a query parameter before; dry run 2026-12-02)
    ok = c.post("/fault", json={"channel": CHANNEL, "mode": "overcount", "pct": 30, "after": 10})
    assert ok.status_code == 200, ok.text


def test_wrong_key_is_refused_by_the_buyer_bad_sensor_signature():
    from buyer import BuyerRefused

    m, _ = merchant(True)
    m.seller.set_fault(FaultIn(channel=CHANNEL, mode="wrong_key"))
    b = buyer_for(m)
    o = offer_for(m, b)
    assert o["sensorFault"] == "wrong_key:0@0"
    with pytest.raises(BuyerRefused) as exc:
        b.verify(o)
    assert exc.value.code == "bad_sensor_signature"


@pytest.mark.parametrize("pct,after,claimed", [(8, 25, 28), (30, 10, 14)])
def test_overcount_is_honest_until_after_then_refused_by_the_buyer_count_mismatch(pct, after, claimed):
    from buyer import BuyerRefused

    m, _ = merchant(True)
    m.seller.set_fault(FaultIn(channel=CHANNEL, mode="overcount", pct=pct, after=after))
    b = buyer_for(m)
    acc = None
    for n in range(1, after + 1):  # honest readings, verified and paid
        o = offer_for(m, b, acc)
        assert o["service"]["cumulativeReadings"] == n
        b.countersign(o)
        acc = (o["voucher"]["nonce"], int(o["voucher"]["cumulativeAmount"]))
    o = offer_for(m, b, acc)
    assert o["service"]["cumulativeReadings"] == claimed  # +2 at 26 (8 %), +3 at 11 (30 %)
    with pytest.raises(BuyerRefused) as exc:
        b.verify(o)
    assert exc.value.code == "count_mismatch"


def test_fast_sells_without_waiting_for_the_sampling_interval():
    m, clock = merchant(True)
    m.seller.set_fault(FaultIn(channel=CHANNEL, mode="fast"))
    b = buyer_for(m)
    acc = None
    for _ in range(4):
        o = offer_for(m, b, acc)
        b.countersign(o)
        acc = (o["voucher"]["nonce"], int(o["voucher"]["cumulativeAmount"]))
        clock.t += 0.5  # the buyer asks every 0.5 s
    assert clock.slept == 0.0  # an honest sensor would have waited 2 s per reading

    h, hclock = merchant(False)  # control: the honest sensor waits a full interval
    hb = buyer_for(h)
    acc = None
    for _ in range(2):
        o = offer_for(h, hb, acc)
        hb.countersign(o)
        acc = (o["voucher"]["nonce"], int(o["voucher"]["cumulativeAmount"]))
        hclock.t += 0.5
    assert hclock.slept > 1.0
