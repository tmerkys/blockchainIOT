"""v3.1 G2: sensor_data end to end on anvil, with the SAME v3 contract (seller-first).

Sensor (merchant role) signs reading + voucher -> gateway relays the offer -> buyer
(device role) verifies and countersigns -> gateway checks and countersigns -> settle() /
hold + close() on anvil. Funds go to the sensor owner's `payout`. Real time (one sample
per 2 s), ~10 s.
"""

import pytest

from anvil_rig import Rig, anvil_rig


@pytest.fixture
def rig():
    yield from anvil_rig("sensor_data")


def test_sensor_readings_settle_and_close_on_the_unchanged_contract(rig: Rig):
    state = rig.transport.channel_state(rig.channel)  # what the buyer does first (primes paid)
    rig.buyer.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    rig.buyer.start_session("readings-e2e")

    # 1. one reading, settled on chain
    p = rig.buyer.buy(rig.transport)
    out = p.response
    assert out["submitted"] and out["txHash"], out
    rcpt = rig.w3.eth.get_transaction_receipt(out["txHash"])
    ev = rig.contract.events.Settled().process_receipt(rcpt)[0]["args"]
    assert (ev["channel"], ev["nonce"], ev["payout"]) == (rig.channel, 1, rig.payout)
    assert rig.paid() == 10**12 == rig.w3.eth.get_balance(rig.payout)
    # the buyer has both latency starting points (offer request and voucher POST)
    assert p.t0 < p.t_offer <= p.t1 and rig.transport.last_marks is not None

    # 2. channel mode: two held readings, then close() with the last
    held = [rig.buyer.buy(rig.transport, hold=True) for _ in range(2)]
    assert all(h.response["held"] for h in held)
    close = {k: v for k, v in held[-1].body.items() if k != "hold"}
    close["close"] = True
    c = rig.g.post("/voucher", json=close)
    assert c.status_code == 200 and c.json()["closed"], c.text
    assert rig.w3.eth.get_balance(rig.payout) == 3 * 10**12
    assert rig.channel_tuple()[7] is True  # closed


def test_bad_sensor_signature_buyer_refuses_and_nothing_reaches_the_chain(rig: Rig):
    from buyer import BuyerRefused

    rig.buyer.start_session("bad-sig")
    offer = rig.transport.request_offer(rig.buyer.offer_request())
    offer["sigReading"] = "0x" + "22" * 65
    before = rig.w3.eth.block_number
    with pytest.raises(BuyerRefused) as exc:
        rig.buyer.countersign(offer)
    assert exc.value.code == "bad_sensor_signature"
    assert rig.w3.eth.block_number == before and rig.paid() == 0
