"""v3.1 G2: sensor_data through the real gateway (seller-first, fair exchange).

Real gateway app + real sensor (merchant) app + real buyer, in-process, no chain (hold
path; settlement on anvil is e2e/test_sensor_anvil.py). Real clocks: the sensor issues at
most one sample per 2 s, so a few tests take seconds.
"""

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent import AgentConfig  # noqa: E402
from buyer import SensorBuyer  # noqa: E402
from gateway.api import create_app as gateway_app  # noqa: E402
from gateway.merchant_client import MerchantClient  # noqa: E402
from gateway.policy import IMPLAUSIBLE_RATE, PolicyRejected, ServicePolicy  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app as merchant_app  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from shared.voucher import Voucher  # noqa: E402
from transport.http_client import GatewayError, HttpTransport  # noqa: E402

CHAIN_ID = 84532
CONTRACT = "0x00000000000000000000000000000000000000cD"
CHANNEL = "0x00000000000000000000000000000000000000AB"
PAYOUT = "0x00000000000000000000000000000000000000Ee"
SENSOR = get_profile("sensor_data")


@pytest.fixture
def rig():
    device, gateway = Account.create(), Account.create()
    sensor = Merchant(MerchantConfig(
        private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=CHAIN_ID, verifying_contract=CONTRACT,
        profile_id="sensor_data", allowed=["testclient"], location="pi_separate_process"))
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=gateway.key.hex(),
        device_address=device.address, merchant_address=sensor.address, policy=True,
        merchant_url="http://merchant", merchant_plain_http=True, service_profile="sensor_data"))
    relayer.policy._paid_of = lambda ch: 0
    relayer.merchant = MerchantClient("http://testserver", session=TestClient(merchant_app(sensor)))
    g = TestClient(gateway_app(relayer))
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=CHAIN_ID, profile=SENSOR)
    buyer = SensorBuyer(account=device, config=cfg, sensor_address=sensor.address)
    buyer.start_session("s1")
    return SimpleNamespace(g=g, buyer=buyer, sensor=sensor, relayer=relayer,
                           t=HttpTransport("http://testserver", session=g))


def test_buyer_buys_readings_on_the_hold_path(rig):
    for k in range(1, 4):
        p = rig.buyer.buy(rig.t, hold=True)
        assert p.response["held"] and p.response["merchantLocation"] == "pi_separate_process"
        assert p.body["service"]["cumulativeReadings"] == k
    assert rig.buyer.cumulative_amount == 3 * 10**12


def test_a_buyer_that_takes_a_reading_and_never_signs_gets_no_more(rig):
    """Fair exchange bound: the sensor's loss is exactly one reading per channel."""
    rig.buyer.buy(rig.t, hold=True)  # reading 1, paid
    taken = rig.t.request_offer(rig.buyer.offer_request())  # reading 2: taken, never countersigned
    issued = {taken["reading"]}
    for _ in range(3):
        nxt = dict(rig.buyer.offer_request(), nonce=rig.buyer.nonce + 2)  # tries to skip ahead
        with pytest.raises(GatewayError) as exc:
            rig.t.request_offer(nxt)
        assert exc.value.status == 422 and exc.value.body["code"] == "unpaid_offer"
        again = rig.t.request_offer(rig.buyer.offer_request())  # offer 2 again: the same reading
        issued.add(again["reading"])
    assert issued == {taken["reading"]}  # one unpaid reading in total, nothing new issued
    # Paying offer 2 late reopens the channel.
    body = rig.buyer.countersign(taken, hold=True)
    assert rig.g.post("/voucher", json=body).status_code == 200
    assert rig.t.request_offer(rig.buyer.offer_request())["service"]["cumulativeReadings"] == 3


def test_voucher_signed_by_the_sensor_but_not_relayed_is_refused(rig):
    """A voucher the sensor signed out of band (not an offer this gateway relayed)."""
    offer = rig.t.request_offer(rig.buyer.offer_request())
    v = offer["voucher"]
    forged = Voucher(channel=v["channel"], nonce=v["nonce"], cumulativeAmount=int(v["cumulativeAmount"]) + 1,
                     serviceRef=v["serviceRef"], deadline=v["deadline"])
    from eth_account.messages import encode_typed_data
    sig_dev = rig.buyer.account.sign_message(encode_typed_data(full_message=forged.to_typed_data(
        chain_id=CHAIN_ID, verifying_contract=CONTRACT))).signature.to_0x_hex()
    body = {"voucher": {**v, "cumulativeAmount": str(forged.cumulativeAmount)}, "sigDevice": sig_dev,
            "sigMerchant": rig.sensor._sign(forged), "profile": "sensor_data", "service": offer["service"],
            "hold": True}
    r = rig.g.post("/voucher", json=body)
    # the policy sees amount != baseline + price first; either way nothing is accepted
    assert r.status_code == 422 and r.json()["code"] in ("amount_mismatch", "offer_not_relayed"), r.text
    # same content as relayed but re-signed by the sensor for another deadline: not relayed
    forged2 = Voucher(channel=v["channel"], nonce=v["nonce"], cumulativeAmount=int(v["cumulativeAmount"]),
                      serviceRef=v["serviceRef"], deadline=v["deadline"] + 1)
    sig_dev2 = rig.buyer.account.sign_message(encode_typed_data(full_message=forged2.to_typed_data(
        chain_id=CHAIN_ID, verifying_contract=CONTRACT))).signature.to_0x_hex()
    body2 = {**body, "voucher": {**v, "deadline": forged2.deadline}, "sigDevice": sig_dev2,
             "sigMerchant": rig.sensor._sign(forged2)}
    r2 = rig.g.post("/voucher", json=body2)
    assert (r2.status_code, r2.json().get("code")) == (422, "offer_not_relayed"), r2.text


def test_relayed_voucher_with_a_merchant_signature_from_another_key_is_refused(rig):
    offer = rig.t.request_offer(rig.buyer.offer_request())
    body = rig.buyer.countersign(offer, hold=True)
    body["sigMerchant"] = "0x" + Account.create().sign_message(
        __import__("eth_account").messages.encode_defunct(text="x")).signature.hex().removeprefix("0x")
    r = rig.g.post("/voucher", json=body)
    assert r.status_code == 422 and "bad merchant sig" in r.json()["reason"], r.text


def test_plaintext_that_does_not_hash_to_the_serviceRef_is_refused(rig):
    offer = rig.t.request_offer(rig.buyer.offer_request())
    body = rig.buyer.countersign(offer, hold=True)
    body["service"] = {**body["service"], "towerId": "another-tower"}
    r = rig.g.post("/voucher", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "serviceRef_mismatch")


def test_missing_sensor_signature_is_refused(rig):
    offer = rig.t.request_offer(rig.buyer.offer_request())
    body = rig.buyer.countersign(offer, hold=True)
    del body["sigMerchant"]
    r = rig.g.post("/voucher", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "merchant_sig_missing")


def test_offer_on_a_buyer_first_gateway_is_refused():
    relayer = Relayer(config=RelayerConfig(chain_id=CHAIN_ID, payment_channel=CONTRACT, policy=True))
    r = TestClient(gateway_app(relayer)).post("/offer", json={"channel": CHANNEL, "sessionId": "s", "nonce": 1,
                                                              "baseline": 0, "profile": "ev_charging"})
    assert (r.status_code, r.json()["code"]) == (422, "not_seller_first")


# --- rate: readings faster than the sampling rate -> implausible_rate --------------------


def _sensor_voucher(k, ts, session="s1"):
    f = {"sessionId": session, "cumulativeUnits": k, "cumulativeReadings": k, "timestamp": int(ts),
         "readingHash": "0x" + "ab" * 32, "towerId": "magis-tower-01"}
    return SimpleNamespace(channel=CHANNEL, nonce=k, cumulativeAmount=SENSOR.amount(k),
                           serviceRef=SENSOR.service_ref(f)), f


def _drive(interval_s, duration_s):
    pol, t = ServicePolicy(SENSOR, paid_of=lambda ch: 0), 0.0
    k = 0
    while t < duration_s:
        k += 1
        v, f = _sensor_voucher(k, 1_800_000_000 + t)
        try:
            pol.admit(v, f, "sensor_data", 5_000.0 + t + 0.05)
        except PolicyRejected as exc:
            assert exc.code == IMPLAUSIBLE_RATE
            return t
        t += interval_s
    return None


def test_readings_at_the_sampling_rate_are_accepted_for_30_minutes():
    assert _drive(2.0, 30 * 60) is None


def test_readings_faster_than_the_sampling_rate_are_refused_once_the_bucket_is_spent():
    """1 reading/s against 0.5/s. The bucket starts at slack_s = 3 s (1.5 readings) on a fresh
    channel, so refusal comes after a few seconds, not on the first voucher (burst, as for toll)."""
    t = _drive(1.0, 600)
    assert t is not None and 1.0 <= t <= 10.0, t


def test_gateway_restart_with_a_pending_offer_fails_closed(rig):
    """Author's decision: a gateway restart must NOT unblock a channel. The new gateway has
    no relay record, so it cannot report the pending offer accepted; the sensor refuses
    (`unpaid_offer`) and the channel needs a new one. Otherwise a gateway colluding with the
    buyer could restart to get free readings."""
    rig.buyer.buy(rig.t, hold=True)  # reading 1 paid; the sensor now holds offer 1 as pending until told
    restarted = Relayer(config=rig.relayer.config)  # same config, empty memory
    restarted.policy._paid_of = lambda ch: 0
    restarted.merchant = rig.relayer.merchant
    t2 = HttpTransport("http://testserver", session=TestClient(gateway_app(restarted)))
    with pytest.raises(GatewayError) as exc:
        t2.request_offer(rig.buyer.offer_request())
    assert exc.value.status == 422 and exc.value.body["code"] == "unpaid_offer"
