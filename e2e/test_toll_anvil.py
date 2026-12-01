"""v3.1 G1: the toll profile end to end on anvil, with the SAME v3 contract.

On-board unit (device role) -> gateway (F2 policy with the toll limit) -> toll operator
(merchant role, its own segment counter) -> PaymentChannel on anvil. Real time: one
segment per 4 s at 90 km/h, so this test takes ~20 s.
"""

import pytest

from anvil_rig import Rig, anvil_rig


@pytest.fixture
def rig():
    yield from anvil_rig("toll")


def test_toll_session_settles_and_closes_on_the_unchanged_contract(rig: Rig):
    import time

    tick = rig.profile.simulator.tick_seconds
    assert rig.g.get(f"/channel/{rig.channel}").status_code == 200  # what the OBU does first (primes paid)
    rig.meter.start_session("toll-e2e")

    # 1. per-tick settlement: one real settle() on chain
    time.sleep(tick)
    body = rig.body()
    assert body["service"]["segmentId"] == body["service"]["cumulativeUnits"]
    r = rig.g.post("/voucher", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["submitted"] and out["txHash"], out
    rcpt = rig.w3.eth.get_transaction_receipt(out["txHash"])
    ev = rig.contract.events.Settled().process_receipt(rcpt)[0]["args"]
    first = int(body["voucher"]["cumulativeAmount"])
    assert (ev["channel"], ev["nonce"], ev["payout"]) == (rig.channel, 1, rig.payout)
    assert rig.paid() == first == rig.profile.amount(body["service"]["cumulativeUnits"])
    assert rig.w3.eth.get_balance(rig.payout) == first

    # 2. channel mode: held vouchers (operator countersigns each), then one close()
    held = []
    for _ in range(3):
        time.sleep(tick)
        b = rig.body(hold=True)
        h = rig.g.post("/voucher", json=b)
        assert h.status_code == 200 and h.json()["held"], h.text
        held.append(b)
    close = {k: v for k, v in held[-1].items() if k != "hold"}
    close["close"] = True
    c = rig.g.post("/voucher", json=close)
    assert c.status_code == 200 and c.json()["closed"], c.text
    final = int(held[-1]["voucher"]["cumulativeAmount"])
    assert rig.w3.eth.get_balance(rig.payout) == final
    assert held[-1]["service"]["cumulativeUnits"] >= 4  # four ticks, one segment or more each


def test_toll_operator_refuses_an_over_claim_and_nothing_is_sent(rig: Rig):
    """The OBU claims 2 more segments than it passed: inside the gateway's 130 km/h
    bucket, outside the operator's 4.4 % + 1 segment allowance -> meter_mismatch.

    Sized against BOTH limits (docs/ai_errors.md #18, #34): a fresh channel's bucket
    holds only slack_s = 5 s of 130 km/h (1.8 segments), so the over-claim goes on a
    voucher 20 s after the first, when the bucket holds ~8 segments and the honest
    count is ~6."""
    import time

    import shared.voucher as sv
    from eth_account.messages import encode_typed_data

    tick = rig.profile.simulator.tick_seconds
    rig.g.get(f"/channel/{rig.channel}")
    rig.meter.start_session("toll-over")
    time.sleep(tick)
    first = rig.g.post("/voucher", json=rig.body(hold=True))
    assert first.status_code == 200, first.text
    time.sleep(5 * tick)
    good = rig.body(hold=True)
    units = good["service"]["cumulativeUnits"] + 2
    fields = {**good["service"], "cumulativeUnits": units, "segmentId": units}
    v = sv.Voucher(channel=good["voucher"]["channel"], nonce=good["voucher"]["nonce"],
                   cumulativeAmount=rig.profile.amount(units), serviceRef=rig.profile.service_ref(fields),
                   deadline=good["voucher"]["deadline"])
    sig = rig.device.sign_message(encode_typed_data(full_message=v.to_typed_data(
        chain_id=31337, verifying_contract=rig.contract.address))).signature
    body = {**good, "service": fields, "sigDevice": "0x" + bytes(sig).hex(),
            "voucher": {**good["voucher"], "cumulativeAmount": str(v.cumulativeAmount),
                        "serviceRef": "0x" + v.serviceRef.hex()}}
    before = rig.w3.eth.block_number
    r = rig.g.post("/voucher", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "meter_mismatch"), r.text
    assert rig.w3.eth.block_number == before and rig.paid() == 0
