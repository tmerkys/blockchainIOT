"""v3.1 G3: agent_compute through the real gateway and the real edge server (merchant).

In-process, no chain (hold path). Shows the ORDER of checks: the budget is checked before
the gateway calls the edge server, so `budget_exceeded` is HTTP 422 with no merchant
request and nothing sent.
"""

import json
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
from gateway.policy import ServicePolicy  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app as merchant_app  # noqa: E402
from shared.profiles import PROFILES_FILE, get_profile, profile_from_dict  # noqa: E402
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


def _rig(profile):
    import time

    clock = Clock(time.time())  # agent AND edge server on one simulated clock starting now
    device, gateway = Account.create(), Account.create()
    server = Merchant(MerchantConfig(
        private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=CHAIN_ID, verifying_contract=CONTRACT,
        profile_id="agent_compute", allowed=["testclient"]), profile=profile, clock=clock)
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=gateway.key.hex(),
        device_address=device.address, merchant_address=server.address, policy=True,
        merchant_url="http://merchant", merchant_plain_http=True, service_profile="agent_compute"))
    relayer.policy = ServicePolicy(profile, paid_of=lambda ch: 0)
    client = MerchantClient("http://testserver", session=TestClient(merchant_app(server)))
    calls = []
    real = client.countersign
    client.countersign = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
    relayer.merchant = client
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=CHAIN_ID, profile=profile)
    agent = DeviceAgent(account=device, config=cfg, transport=LoggingTransport(stream=None))
    counter = meter_for(cfg, power_kw=None, tick_seconds=None, seed=1)
    counter.time_fn, counter.sleep_fn = clock, clock.sleep
    counter.start_session("job-1")
    g = TestClient(gateway_app(relayer))
    return agent, counter, g, calls, server


def _body(agent, counter):
    return HttpTransport("http://x").build_request(agent.handle_event(counter.tick()), hold=True)


def test_within_budget_requests_are_held_and_countersigned():
    agent, counter, g, calls, server = _rig(get_profile("agent_compute"))
    body = _body(agent, counter)
    assert body["service"]["cumulativeRequests"] == body["service"]["cumulativeUnits"] == 1
    r = g.post("/voucher", json=body)
    assert r.status_code == 200 and r.json()["held"], r.text
    assert len(calls) == 1


def test_over_budget_is_refused_before_the_edge_server_is_asked():
    """UNIT-TEST-ONLY BUDGET (2 requests per 60 s, not the live profile's 40), so the third
    request exceeds it within the starting rate slack (3 requests)."""
    raw = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))["agent_compute"]
    raw["max_amount_per_window"] = {"window_s": 60, "max_wei": 2 * 10**12}
    agent, counter, g, calls, server = _rig(profile_from_dict("agent_compute", raw))
    for _ in range(2):
        assert g.post("/voucher", json=_body(agent, counter)).status_code == 200
    assert len(calls) == 2
    r = g.post("/voucher", json=_body(agent, counter))
    assert (r.status_code, r.json()["code"]) == (422, "budget_exceeded"), r.text
    assert len(calls) == 2  # the edge server was not asked; nothing sent


def test_unserved_requests_are_refused_by_the_edge_server():
    """Claims 3 requests when 1 was served: inside the gateway's starting slack (3 requests),
    outside the edge server's 0 % + 1 request (sized against both limits, #18/#34/#39)."""
    agent, counter, g, calls, server = _rig(get_profile("agent_compute"))
    counter.cumulative_mwh += 2  # the agent claims 2 requests it was never served
    r = g.post("/voucher", json=_body(agent, counter))
    assert (r.status_code, r.json()["code"]) == (422, "meter_mismatch"), r.text
