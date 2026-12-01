"""v3.1 G3: agent_compute end to end on anvil, with the SAME v3 contract.

Agent script (device role) -> gateway (budget per sliding window, server rate limit) ->
edge server (merchant role, exact request count) -> PaymentChannel. Real time (one request
per 2 s). The deposit is the agent's absolute budget cap, enforced by the existing contract
check `cumulativeAmount <= deposit` (no contract change).
"""

import pytest

from anvil_rig import Rig, anvil_rig

PRICE = 10**12  # wei per request (profile agent_compute)


@pytest.fixture
def rig():
    yield from anvil_rig("agent_compute")


@pytest.fixture
def small_rig():
    yield from anvil_rig("agent_compute", deposit_wei=3 * PRICE)  # the agent may spend 3 requests, ever


def _start(rig: Rig, session: str):
    state = rig.g.get(f"/channel/{rig.channel}").json()
    rig.agent.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    rig.meter.start_session(session)


def test_agent_requests_settle_and_close_on_the_unchanged_contract(rig: Rig):
    _start(rig, "job-e2e")
    body = rig.body()
    assert body["service"]["cumulativeRequests"] == 1
    r = rig.g.post("/voucher", json=body)
    assert r.status_code == 200 and r.json()["submitted"], r.text
    assert rig.paid() == PRICE == rig.w3.eth.get_balance(rig.payout)

    held = []
    for _ in range(2):  # build and send each in turn (a body built 2 s earlier fails the clock check)
        held.append(rig.body(hold=True))
        h = rig.g.post("/voucher", json=held[-1])
        assert h.status_code == 200 and h.json()["held"], h.text
    close = {k: v for k, v in held[-1].items() if k != "hold"}
    close["close"] = True
    c = rig.g.post("/voucher", json=close)
    assert c.status_code == 200 and c.json()["closed"], c.text
    assert rig.w3.eth.get_balance(rig.payout) == 3 * PRICE


def test_deposit_is_the_absolute_cap_enforced_by_the_contract(small_rig: Rig):
    """Deposit = 3 requests. Requests 1-3 settle; the 4th is within the gateway's budget and
    rate and the edge server countersigns it, but the contract's `cumulativeAmount <= deposit`
    check would revert, so the gateway refuses it (its gas estimate fails) and sends nothing.
    `paid` stops at the deposit."""
    rig = small_rig
    _start(rig, "job-cap")
    for k in range(1, 4):
        r = rig.g.post("/voucher", json=rig.body())
        assert r.status_code == 200 and r.json()["submitted"], r.text
    assert rig.paid() == 3 * PRICE
    before = rig.w3.eth.block_number
    r = rig.g.post("/voucher", json=rig.body())
    assert r.status_code == 422 and "exceeds deposit" in r.json()["reason"], r.text
    assert rig.w3.eth.block_number == before and rig.paid() == 3 * PRICE
    assert rig.w3.eth.get_balance(rig.payout) == 3 * PRICE
