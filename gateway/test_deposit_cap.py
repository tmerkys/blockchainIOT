"""v3.1: the gateway refuses a voucher above the channel deposit (`exceeds_deposit`), on the
HOLD path too, before the merchant / edge server / sensor is asked; nothing is sent.

Gap present since v3 (docs/ai_errors.md #40): the gateway never read the deposit, so held
vouchers above it were accepted and countersigned, and only the final close() reverted.
In the gateway the deposit is recorded by every channel_state read (GET /channel, the
first-sight paid RPC); here, with no chain, the test records it the same way via
`policy.note_deposit`.
"""

import sys
from pathlib import Path

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for  # noqa: E402
from gateway.api import create_app as gateway_app  # noqa: E402
from gateway.merchant_client import MerchantClient  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app as merchant_app  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from transport.http_client import HttpTransport  # noqa: E402

CHAIN_ID = 84532
CONTRACT = "0x00000000000000000000000000000000000000cD"
CHANNEL = "0x00000000000000000000000000000000000000AB"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _rig(profile_id):
    import time

    profile = get_profile(profile_id)
    clock = Clock(time.time())
    device, gateway = Account.create(), Account.create()
    merchant = Merchant(MerchantConfig(
        private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=CHAIN_ID, verifying_contract=CONTRACT,
        profile_id=profile_id, allowed=["testclient"], gain_seed=5), clock=clock)
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=gateway.key.hex(),
        device_address=device.address, merchant_address=merchant.address, policy=True,
        merchant_url="http://merchant", merchant_plain_http=True, service_profile=profile_id))
    relayer.policy._paid_of = lambda ch: 0
    client = MerchantClient("http://testserver", session=TestClient(merchant_app(merchant)))
    calls = []
    real = client.countersign
    client.countersign = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
    relayer.merchant = client
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=CHAIN_ID, profile=profile)
    agent = DeviceAgent(account=device, config=cfg, transport=LoggingTransport(stream=None))
    meter = meter_for(cfg, power_kw=None, tick_seconds=None, seed=1)
    meter.time_fn = clock
    if hasattr(meter, "sleep_fn"):
        meter.sleep_fn = clock.sleep
    meter.start_session("s1")
    return relayer, TestClient(gateway_app(relayer)), agent, meter, calls, clock, profile


def _held(agent, meter):
    return HttpTransport("http://x").build_request(agent.handle_event(meter.tick()), hold=True)


@pytest.mark.parametrize("profile_id", ["ev_charging", "agent_compute"])
def test_held_voucher_above_the_deposit_is_refused_and_the_merchant_never_called(profile_id):
    relayer, g, agent, meter, calls, clock, profile = _rig(profile_id)
    first = _held(agent, meter)
    # deposit = exactly the first voucher: it is allowed, the next one is not
    relayer.policy.note_deposit(CHANNEL, int(first["voucher"]["cumulativeAmount"]))
    assert g.post("/voucher", json=first).status_code == 200
    assert len(calls) == 1
    clock.t += 0.3  # a short honest next tick (inside the rate slack; see the test below)
    nxt = _held(agent, meter)
    r = g.post("/voucher", json=nxt)
    assert (r.status_code, r.json()["code"]) == (422, "exceeds_deposit"), r.text
    assert len(calls) == 1  # the merchant / edge server was never asked


def test_honest_ev_voucher_within_the_deposit_is_unaffected():
    relayer, g, agent, meter, calls, clock, _ = _rig("ev_charging")
    relayer.policy.note_deposit(CHANNEL, 10**18)
    for _ in range(3):
        # short steps: the gateway's rate check runs on the real clock, so the honest
        # vouchers stay inside the starting slack (3 s of max-rate energy)
        clock.t += 0.3
        r = g.post("/voucher", json=_held(agent, meter))
        assert r.status_code == 200, r.text
    assert len(calls) == 3


def test_seller_offer_above_the_deposit_is_not_relayed_to_the_buyer():
    from buyer import SensorBuyer
    from transport.http_client import GatewayError

    sensor = Merchant(MerchantConfig(
        private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=CHAIN_ID, verifying_contract=CONTRACT,
        profile_id="sensor_data", allowed=["testclient"]))
    device = Account.create()
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=Account.create().key.hex(),
        device_address=device.address, merchant_address=sensor.address, policy=True,
        merchant_url="http://merchant", merchant_plain_http=True, service_profile="sensor_data"))
    relayer.policy._paid_of = lambda ch: 0
    relayer.merchant = MerchantClient("http://testserver", session=TestClient(merchant_app(sensor)))
    relayer.policy.note_deposit(CHANNEL, 10**12 - 1)  # less than one reading
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=CHAIN_ID,
                      profile=get_profile("sensor_data"))
    buyer = SensorBuyer(account=device, config=cfg, sensor_address=sensor.address)
    t = HttpTransport("http://testserver", session=TestClient(gateway_app(relayer)))
    with pytest.raises(GatewayError) as exc:
        t.request_offer(buyer.offer_request())
    assert exc.value.status == 422 and exc.value.body["code"] == "exceeds_deposit"
    assert "reading" not in exc.value.body  # the buyer got no reading
