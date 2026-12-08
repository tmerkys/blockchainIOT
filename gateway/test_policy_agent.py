"""v3.1 G3: the gateway's F2 policy with `agent_compute` (budget per sliding window, rate).

Budget: `max_amount_per_window` = 40 requests (4e13 wei) per 60 s, a SLIDING window over
accepted amounts (Δ cumulativeAmount, gateway clock), so the budget cannot be doubled at a
window boundary. Rate: the edge server's limit, 1 request/s, same token bucket as the
other profiles (fresh channel starts at slack 3 s = 3 requests; cap 30 s = 30 requests).
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from gateway.policy import BUDGET_EXCEEDED, IMPLAUSIBLE_RATE, PolicyRejected, ServicePolicy  # noqa: E402
from shared.profiles import PROFILES_FILE, get_profile, profile_from_dict  # noqa: E402

AGENT = get_profile("agent_compute")
CHANNEL = "0x00000000000000000000000000000000000000AB"
T0 = 1_800_000_000.0
G0 = 5_000.0
BUDGET_REQUESTS = AGENT.window.max_wei // AGENT.amount(1)  # 40


class Agent:
    """Vouchers as device/agent.py builds them for agent_compute: one per served request."""

    def __init__(self):
        self.n = 0

    def voucher(self, t):
        self.n += 1
        f = {"sessionId": "job-1", "cumulativeUnits": self.n, "cumulativeRequests": self.n, "timestamp": int(T0 + t)}
        return SimpleNamespace(channel=CHANNEL, nonce=self.n, cumulativeAmount=AGENT.amount(self.n),
                               serviceRef=AGENT.service_ref(f)), f


class Run:
    def __init__(self, profile=AGENT):
        self.pol, self.agent, self.p = ServicePolicy(profile, paid_of=lambda ch: 0), Agent(), profile
        self.accepted: list[float] = []

    def request(self, t):
        """One request at gateway time G0 + t. Returns None if accepted, else the refusal code.
        A refused request is not counted by the agent (it was not paid, so not served)."""
        v, f = self.agent.voucher(t)
        try:
            self.pol.admit(v, f, self.p.id, G0 + t)
        except PolicyRejected as exc:
            self.agent.n -= 1
            return exc.code
        self.accepted.append(t)
        return None


def test_profile_tolerance_is_zero_and_allowance_one_request():
    """Author's rule: no physical noise -> tolerance 2 x 0 x 1.1 = 0; allowance 1 (one in-flight request)."""
    assert AGENT.meter_tolerance == 0.0 and AGENT.meter_timing_allowance_units == 1.0
    assert (AGENT.simulator.jitter, AGENT.simulator.meter_noise) == (0.0, 0.0)
    assert BUDGET_REQUESTS == 40 and AGENT.window.window_s == 60


def test_a_request_count_with_noise_is_refused_at_load():
    raw = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))["agent_compute"]
    raw["simulator"] = {**raw["simulator"], "meter_noise": 0.01}
    with pytest.raises(ValueError, match="no physical noise"):
        profile_from_dict("agent_bad", raw)


def test_within_budget_passes_for_30_minutes():
    """The nominal agent (1 request / 2 s = 30 per minute) stays under 40 per 60 s."""
    run = Run()
    t = 0.0
    while t < 30 * 60:
        assert run.request(t) is None, t
        t += 2.0


def test_over_budget_is_refused_budget_exceeded():
    """0.9 requests/s: under the server's 1/s rate limit, over the 40-per-60-s budget."""
    run = Run()
    t, code = 0.0, None
    while code is None and t < 120:
        code = run.request(t)
        t += 1 / 0.9
    assert code == BUDGET_EXCEEDED
    assert len(run.accepted) == BUDGET_REQUESTS  # exactly the budget, then refused


def test_sliding_window_cannot_be_doubled_at_a_window_boundary():
    """The budget is spent at the END of a would-be fixed window [0, 60): one request at
    t = 0, then 39 in [31.5, 58.5] (a burst the token bucket allows after idling). A fixed
    window restarting at t = 60 would allow another 40 at once (80 in ~30 s). The sliding
    window allows only what has expired: by t = 90 just the t = 0 request -> 1 more."""
    run = Run()
    assert run.request(0.0) is None
    for i in range(39):
        assert run.request(31.5 + i * 27 / 38) is None
    assert len(run.accepted) == BUDGET_REQUESTS
    codes = []
    t = 60.25
    while t < 90.0:
        codes.append(run.request(t))
        t += 0.5
    accepted_after_boundary = [x for x in run.accepted if x >= 60.0]
    assert len(accepted_after_boundary) == 1  # a fixed window would have allowed 40 here
    assert all(c in (None, BUDGET_EXCEEDED) for c in codes) and codes.count(BUDGET_EXCEEDED) == len(codes) - 1
    # and in every 60 s span the total stays within the budget
    for start in [x - 60.0 for x in run.accepted]:
        assert sum(1 for x in run.accepted if start < x <= start + 60.0) <= BUDGET_REQUESTS


def test_budget_frees_up_as_old_requests_leave_the_window():
    run = Run()
    for i in range(40):
        assert run.request(i * 1.2) is None  # 40 requests in [0, 46.8]
    assert run.request(50.0) == BUDGET_EXCEEDED
    assert run.request(60.5) is None  # the t = 0 request has left the window


def test_request_rate_above_the_server_limit_is_implausible_rate():
    """2 requests/s against the 1/s limit, fresh channel: refused once the starting slack
    (3 requests) is spent: a few seconds, not the first request (bucket burst, as G1/G2)."""
    run = Run()
    t, code = 0.0, None
    while code is None and t < 60:
        code = run.request(t)
        t += 0.5
    assert code == IMPLAUSIBLE_RATE and 1.0 <= t <= 10.0, (code, t)
