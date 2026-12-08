"""v3.1 G2: the seller-first buyer refuses bad offers before it signs (and sends nothing)."""

import copy
import sys
from pathlib import Path

import pytest
from eth_account import Account
from eth_utils import keccak
from hexbytes import HexBytes

_HERE = Path(__file__).resolve().parent
for p in (str(_HERE.parent), str(_HERE), str(_HERE.parent / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent import AgentConfig  # noqa: E402
from buyer import BuyerRefused, SensorBuyer  # noqa: E402
from merchant.sensor import OfferRequest  # noqa: E402
from merchant.service import Merchant, MerchantConfig  # noqa: E402
from profiles import get_profile  # noqa: E402

SENSOR = get_profile("sensor_data")
CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t=1_800_000_001.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeGateway:
    """Relays offer requests to the sensor and records what the buyer POSTs (nothing if refused)."""

    def __init__(self, merchant, tamper=None):
        self.m, self.tamper, self.sent, self.accepted = merchant, tamper, [], None

    def request_offer(self, body):
        acc = None if self.accepted is None else {"nonce": self.accepted[0], "cumulativeAmount": self.accepted[1]}
        offer = self.m.seller.offer(OfferRequest(**body, lastAccepted=acc))
        return self.tamper(copy.deepcopy(offer)) if self.tamper else offer

    def send_body(self, body):
        self.sent.append(body)
        self.accepted = (body["voucher"]["nonce"], int(body["voucher"]["cumulativeAmount"]))
        return {"accepted": True, "held": True}


@pytest.fixture
def rig():
    clock = Clock()
    m = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                verifying_contract=CONTRACT, profile_id="sensor_data", allowed=["x"]), clock=clock)
    m.seller._sleep = clock.sleep
    cfg = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=84532, profile=SENSOR)
    buyer = SensorBuyer(account=Account.create(), config=cfg, sensor_address=m.address, clock=clock)
    buyer.start_session("s1")
    return m, buyer, clock


def test_honest_offers_are_countersigned_and_sent(rig):
    m, buyer, _ = rig
    gw = FakeGateway(m)
    for k in range(1, 6):
        p = buyer.buy(gw, hold=True)
        assert p.body["service"]["cumulativeReadings"] == k and p.body["sigMerchant"] and p.body["sigDevice"]
        assert p.reading_verify_ms >= 0 and p.offer_ms >= 0
    assert len(gw.sent) == 5 and buyer.cumulative_amount == 5 * 10**12


def _refused(rig, tamper):
    m, buyer, _ = rig
    gw = FakeGateway(m, tamper)
    with pytest.raises(BuyerRefused) as exc:
        buyer.buy(gw, hold=True)
    assert gw.sent == []  # no countersignature, nothing sent
    assert buyer.nonce == 0 and buyer.count == 0  # state not advanced
    return exc.value.code


def test_reading_signed_by_another_key_is_refused(rig):
    other = Account.create()

    def forge(o):
        from shared.voucher import sign_sensor_reading
        f = o["service"]
        o["sigReading"] = HexBytes(sign_sensor_reading(
            other, channel=CHANNEL, tower_id=f["towerId"], session_id=f["sessionId"],
            cumulative_readings=f["cumulativeReadings"], reading_hash=f["readingHash"], timestamp=f["timestamp"],
            chain_id=84532, verifying_contract=CONTRACT)).to_0x_hex()
        return o
    assert _refused(rig, forge) == "bad_sensor_signature"


def test_voucher_signed_by_another_key_is_refused(rig):
    def forge(o):
        o["sigMerchant"] = "0x" + "11" * 65
        return o
    assert _refused(rig, forge) == "bad_sensor_signature"


def test_altered_reading_is_refused(rig):
    def forge(o):
        o["reading"] = o["reading"].replace("temperatureC\":", "temperatureC\":1")
        return o
    assert _refused(rig, forge) == "reading_hash_mismatch"


def test_reading_and_hash_both_replaced_breaks_the_sensor_signature(rig):
    def forge(o):
        o["reading"] = '{"fake":1}'
        o["service"]["readingHash"] = HexBytes(keccak(b'{"fake":1}')).to_0x_hex()
        return o
    assert _refused(rig, forge) == "bad_sensor_signature"


def test_counting_a_reading_the_buyer_did_not_get_is_count_mismatch(rig):
    m, buyer, _ = rig
    buyer.count = -1  # as if the sensor claims one more reading than the buyer received
    gw = FakeGateway(m)
    with pytest.raises(BuyerRefused) as exc:
        buyer.buy(gw, hold=True)
    assert exc.value.code == "count_mismatch" and gw.sent == []


def test_amount_above_price_is_refused_even_when_the_sensor_signed_it(rig):
    """A (dishonest) sensor bills 2 readings for 1 and signs that voucher with its own key:
    signatures and serviceRef check out, the price does not."""
    m = rig[0]

    def overbill(o):
        from shared.voucher import Voucher
        v = o["voucher"]
        v["cumulativeAmount"] = str(int(v["cumulativeAmount"]) + 10**12)
        o["sigMerchant"] = m._sign(Voucher(channel=v["channel"], nonce=v["nonce"],
                                           cumulativeAmount=int(v["cumulativeAmount"]),
                                           serviceRef=v["serviceRef"], deadline=v["deadline"]))
        return o
    assert _refused(rig, overbill) == "amount_mismatch"


def test_offer_for_another_channel_is_refused(rig):
    def forge(o):
        o["voucher"]["channel"] = "0x00000000000000000000000000000000000000Ac"
        return o
    assert _refused(rig, forge) == "wrong_channel"


def test_offer_from_another_tower_is_refused(rig):
    def forge(o):
        o["service"]["towerId"] = "other-tower"
        return o
    assert _refused(rig, forge) == "wrong_tower"
