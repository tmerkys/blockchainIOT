"""v3.1 G2: the sensor (merchant role, seller-first) issues signed offers.

Unit level: the sensor's own logic on a simulated clock. The gateway's part of the fair
exchange (reporting `lastAccepted`) is played by the test; gateway/test_sensor_flow.py
runs it through the real gateway.
"""

import sys
from pathlib import Path

import pytest
from eth_account import Account
from eth_utils import keccak
from hexbytes import HexBytes

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from merchant.sensor import OfferRequest, SellerRefused  # noqa: E402
from merchant.service import CountersignRequest, Merchant, MerchantConfig, MerchantRefused  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from shared.voucher import Voucher, recover_sensor_reading_signer  # noqa: E402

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


def sensor(clock=None):
    clock = clock or Clock()
    m = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                verifying_contract=CONTRACT, profile_id="sensor_data", allowed=["testclient"]),
                 clock=clock)
    m.seller._sleep = clock.sleep
    return m, clock


def req(nonce, *, session="s1", baseline=0, accepted=None):
    return OfferRequest(channel=CHANNEL, sessionId=session, nonce=nonce, baseline=baseline, profile="sensor_data",
                        lastAccepted=None if accepted is None else {"nonce": accepted[0], "cumulativeAmount": accepted[1]})


def accepted_of(offer):
    return offer["voucher"]["nonce"], int(offer["voucher"]["cumulativeAmount"])


def test_offer_is_a_signed_reading_and_a_signed_voucher():
    m, _ = sensor()
    o = m.seller.offer(req(1))
    f, v = o["service"], o["voucher"]
    assert f["cumulativeReadings"] == f["cumulativeUnits"] == 1 and f["towerId"] == "magis-tower-01"
    assert bytes(HexBytes(f["readingHash"])) == keccak(o["reading"].encode("utf-8"))
    assert int(v["cumulativeAmount"]) == 10**12  # one reading at 1e12 wei
    assert bytes(HexBytes(v["serviceRef"])) == SENSOR.service_ref(f)
    assert recover_sensor_reading_signer(
        o["sigReading"], channel=CHANNEL, tower_id=f["towerId"], session_id="s1", cumulative_readings=1,
        reading_hash=f["readingHash"], timestamp=f["timestamp"], chain_id=84532, verifying_contract=CONTRACT,
    ) == m.address
    voucher = Voucher(channel=v["channel"], nonce=v["nonce"], cumulativeAmount=int(v["cumulativeAmount"]),
                      serviceRef=v["serviceRef"], deadline=v["deadline"])
    from eth_account.messages import encode_typed_data
    assert Account.recover_message(encode_typed_data(full_message=voucher.to_typed_data(
        chain_id=84532, verifying_contract=CONTRACT)), signature=HexBytes(o["sigMerchant"])) == m.address


def test_at_most_one_sample_per_interval_per_channel():
    """A full interval after the last sample sold, not just the next grid boundary: the
    first offer here is 0.1 s before a boundary (docs/ai_errors.md #37)."""
    m, clock = sensor(Clock(1_800_000_001.9))
    o1 = m.seller.offer(req(1))
    t1 = clock.t
    o2 = m.seller.offer(req(2, accepted=accepted_of(o1)))
    assert clock.t - t1 == pytest.approx(2.0)
    assert o2["service"]["timestamp"] - o1["service"]["timestamp"] == 2


# --- fair exchange: one unpaid offer per channel -------------------------------------------


def test_no_next_reading_until_the_gateway_reports_the_last_one_accepted():
    m, _ = sensor()
    o1 = m.seller.offer(req(1))
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(2))  # gateway reports nothing accepted
    assert exc.value.code == "unpaid_offer"
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(2, session="s2"))  # a new session does not escape it
    assert exc.value.code == "unpaid_offer"
    o2 = m.seller.offer(req(2, accepted=accepted_of(o1)))  # now it was paid
    assert o2["service"]["cumulativeReadings"] == 2


def test_a_buyer_that_never_pays_costs_exactly_one_reading():
    m, _ = sensor()
    o1 = m.seller.offer(req(1))
    o2 = m.seller.offer(req(2, accepted=accepted_of(o1)))  # o1 paid; o2 taken, never paid
    issued = {o1["reading"], o2["reading"]}
    for _ in range(5):
        with pytest.raises(SellerRefused):
            m.seller.offer(req(3, accepted=accepted_of(o1)))
        again = m.seller.offer(req(2, accepted=accepted_of(o1)))  # asking for offer 2 again
        assert again["repeat"] and again["reading"] == o2["reading"]  # the SAME reading, nothing new
        issued.add(again["reading"])
    paid = 1
    assert len(issued) - paid == 1


def test_gateway_reporting_an_acceptance_the_sensor_never_offered_is_refused():
    m, _ = sensor()
    o1 = m.seller.offer(req(1))
    m.seller.offer(req(2, accepted=accepted_of(o1)))
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(3, accepted=(2, 999)))
    assert exc.value.code == "unpaid_offer"


def test_stale_nonce_and_wrong_baseline_are_refused():
    m, _ = sensor()
    o1 = m.seller.offer(req(1))
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(5, accepted=accepted_of(o1)))
    assert exc.value.code == "stale_nonce"
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(2, accepted=accepted_of(o1), baseline=7))
    assert exc.value.code == "amount_mismatch"


def test_new_session_starts_from_the_last_accepted_amount_and_ids_are_not_reused():
    m, _ = sensor()
    o1 = m.seller.offer(req(1))
    o2 = m.seller.offer(req(2, session="s2", baseline=int(o1["voucher"]["cumulativeAmount"]),
                            accepted=accepted_of(o1)))
    assert o2["service"]["cumulativeReadings"] == 1
    assert int(o2["voucher"]["cumulativeAmount"]) == 2 * 10**12
    with pytest.raises(SellerRefused) as exc:
        m.seller.offer(req(3, session="s1", baseline=int(o2["voucher"]["cumulativeAmount"]),
                           accepted=accepted_of(o2)))
    assert exc.value.code == "session_reused"


def test_a_seller_first_merchant_does_not_countersign():
    m, clock = sensor()
    r = CountersignRequest(voucher={"channel": CHANNEL, "nonce": 1, "cumulativeAmount": 1,
                                    "serviceRef": "0x" + "00" * 32, "deadline": 9}, profile="sensor_data",
                           service={}, t0=clock.t)
    with pytest.raises(MerchantRefused) as exc:
        m.countersign(r)
    assert exc.value.code == "seller_first"


def test_profile_encodes_tower_id_as_keccak_of_utf8():
    from shared.profiles import tower_id_hash
    assert tower_id_hash("magis-tower-01") == keccak(b"magis-tower-01")
    assert tower_id_hash("bokštas-ą") == keccak("bokštas-ą".encode("utf-8"))
