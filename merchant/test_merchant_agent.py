"""v3.1 G3: the edge server (merchant role) counts served requests exactly.

Tolerance 2 x 0 x 1.1 = 0 (no physical noise) plus 1 request (one in flight). The agent
side is the real device counter (`SegmentCounter` for request_counter) on a simulated clock.
"""

import random
import sys
from pathlib import Path

import pytest
from eth_account import Account

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from merchant.service import CountersignRequest, Merchant, MerchantConfig, MerchantRefused  # noqa: E402
from sensor import KwhMeter, SegmentCounter  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

AGENT = get_profile("agent_compute")
CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Rig:
    def __init__(self):
        self.dev, self.mer = Clock(), Clock()
        self.counter = KwhMeter.from_profile(AGENT, seed=1)
        assert isinstance(self.counter, SegmentCounter)
        self.counter.time_fn, self.counter.sleep_fn = self.dev, self.dev.sleep
        self.counter.start_session("job-1")
        self.server = Merchant(MerchantConfig(
            private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532, verifying_contract=CONTRACT,
            profile_id="agent_compute", allowed=["x"]), clock=self.mer)
        self.nonce = 0

    def request(self, latency=0.05, extra=0):
        ev = self.counter.tick()
        self.nonce += 1
        n = ev.cumulative_mwh + extra
        f = {"sessionId": "job-1", "cumulativeUnits": n, "cumulativeRequests": n, "timestamp": ev.timestamp}
        self.mer.t = self.dev.t + latency
        return CountersignRequest(
            voucher={"channel": CHANNEL, "nonce": self.nonce, "cumulativeAmount": AGENT.amount(n),
                     "serviceRef": "0x" + AGENT.service_ref(f).hex(), "deadline": int(self.dev.t) + 300},
            profile="agent_compute", service=f, t0=self.dev.t)


def test_agent_counter_ticks_once_per_request_every_two_seconds():
    rig = Rig()
    t = rig.dev.t
    for k in range(1, 51):
        ev = rig.counter.tick()
        assert ev.cumulative_mwh == k and rig.dev.t - t == pytest.approx(2.0 * k)


def test_honest_agent_is_countersigned_and_counts_differ_by_at_most_one():
    """Latency varying 20-200 ms per request: an honest count is within the one-request
    allowance (an in-flight request), never more."""
    rig, rng = Rig(), random.Random(3)
    for _ in range(300):
        out = rig.server.countersign(rig.request(latency=rng.uniform(0.02, 0.2)))
        assert abs(out["deviceUnits"] - out["merchantUnits"]) <= 1
        assert float(out["merchantUnits"]).is_integer()


@pytest.mark.parametrize("after", [5, 100, 500])
def test_two_unserved_requests_are_refused_meter_mismatch_at_any_point(after):
    """Tolerance 0: unlike ev_charging (1.1 % of the total), the allowance does not grow with
    the session; +2 requests is refused after 5, 100 or 500 requests alike."""
    rig = Rig()
    for _ in range(after - 1):
        rig.server.countersign(rig.request())
    with pytest.raises(MerchantRefused) as exc:
        rig.server.countersign(rig.request(extra=2))
    assert exc.value.code == "meter_mismatch"
