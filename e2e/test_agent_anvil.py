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


def test_deposit_is_the_absolute_cap_gateway_and_contract(small_rig: Rig):
    """Deposit = 3 requests. Requests 1-3 settle. The 4th is refused by the GATEWAY
    (`exceeds_deposit`, v3.1 fix) on both the settle and the hold path, before the edge server
    is asked, and nothing is sent. Independently, the CONTRACT's existing check
    `cumulativeAmount <= deposit` reverts the same voucher fully signed by all three parties.
    `paid` stays at the deposit."""
    from web3.exceptions import ContractLogicError

    rig = small_rig
    _start(rig, "job-cap")
    for _ in range(3):
        r = rig.g.post("/voucher", json=rig.body())
        assert r.status_code == 200 and r.json()["submitted"], r.text
    assert rig.paid() == 3 * PRICE

    calls = []
    real = rig.relayer.merchant.countersign
    rig.relayer.merchant.countersign = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
    before = rig.w3.eth.block_number
    body = rig.body()
    for hold in (False, True):
        r = rig.g.post("/voucher", json={**body, "hold": hold})
        assert (r.status_code, r.json()["code"]) == (422, "exceeds_deposit"), r.text
    assert calls == [] and rig.w3.eth.block_number == before and rig.paid() == 3 * PRICE

    # the contract check, without the gateway's: all three signatures, still reverts
    import shared.voucher as sv
    v = sv.Voucher(channel=body["voucher"]["channel"], nonce=body["voucher"]["nonce"],
                   cumulativeAmount=int(body["voucher"]["cumulativeAmount"]), serviceRef=body["voucher"]["serviceRef"],
                   deadline=body["voucher"]["deadline"])
    sig_m = bytes.fromhex(rig.merchant._sign(v).removeprefix("0x"))
    sig_g = bytes(rig.relayer.sign(v))
    sig_d = bytes.fromhex(body["sigDevice"].removeprefix("0x"))
    call = rig.contract.functions.settle((v.channel, v.nonce, v.cumulativeAmount, v.serviceRef, v.deadline),
                                         sig_d, sig_g, sig_m)
    with pytest.raises(ContractLogicError, match="exceeds deposit"):
        call.call({"from": rig.gateway.address})
