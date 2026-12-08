"""v3.1 G1: the toll operator as the merchant role, with its own segment counter.

The device side is the real OBU meter (`KwhMeter.from_profile(toll)`, a segment
counter on the shared road model); the operator integrates the same model on its own
clock with its own ±2 % gain (±1 segment per 50) and reports whole segments. It
countersigns iff |device − operator| ≤ 4.4 % × operator + 1 segment (channel totals).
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
from sensor import KwhMeter  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

TOLL = get_profile("toll")
TICK = TOLL.simulator.tick_seconds
CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"
T_START = 1_800_000_000.0


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class Rig:
    def __init__(self, *, device_seed=3, merchant_seed=7, session="trip-1"):
        self.dev_clock, self.mer_clock = Clock(T_START), Clock(T_START)
        self.meter = KwhMeter.from_profile(TOLL, seed=device_seed)
        self.meter.time_fn, self.meter.sleep_fn = self.dev_clock, self.dev_clock.sleep  # waits for boundaries
        self.meter.start_session(session)
        self.merchant = Merchant(MerchantConfig(
            private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532, verifying_contract=CONTRACT,
            profile_id="toll", allowed=["testclient"], gain_seed=merchant_seed), clock=self.mer_clock)
        self.nonce = 0

    def tick(self, dt=0.0, latency=0.05, *, extra=0):
        """The OBU's next voucher: at the next segment boundary (after an optional pause `dt`)."""
        self.dev_clock.t += dt
        ev = self.meter.tick()
        self.nonce += 1
        units = ev.cumulative_mwh + extra
        fields = {"sessionId": ev.session_id, "cumulativeUnits": units, "timestamp": ev.timestamp,
                  "segmentId": units}
        req = CountersignRequest(
            voucher={"channel": CHANNEL, "nonce": self.nonce, "cumulativeAmount": TOLL.amount(units),
                     "serviceRef": "0x" + TOLL.service_ref(fields).hex(), "deadline": int(self.dev_clock.t) + 300},
            profile="toll", service=fields, t0=self.dev_clock.t,
        )
        self.mer_clock.t = self.dev_clock.t + latency
        return req


def _code(fn):
    with pytest.raises(MerchantRefused) as exc:
        fn()
    return exc.value.code


@pytest.mark.parametrize("device_seed,merchant_seed", [(1, 2), (5, 9), (11, 3), (42, 42), (3, 7)])
def test_honest_trips_are_countersigned_under_variable_latency(device_seed, merchant_seed):
    """150 segments (10 km), latency 20-200 ms per request, any pair of gain errors."""
    rig, rng = Rig(device_seed=device_seed, merchant_seed=merchant_seed), random.Random(device_seed)
    for _ in range(150):
        out = rig.merchant.countersign(rig.tick(latency=rng.uniform(0.02, 0.2)))
        assert out["sigMerchant"].startswith("0x")
        assert float(out["merchantUnits"]).is_integer()  # a counter: whole segments


def test_operator_count_is_whole_segments_and_close_to_the_device():
    rig = Rig()
    last = None
    for _ in range(50):
        last = rig.merchant.countersign(rig.tick())
    assert abs(last["deviceUnits"] - last["merchantUnits"]) <= 1 + 0.044 * last["merchantUnits"]
    assert 45 <= last["merchantUnits"] <= 55  # 50 ticks of ~1 segment at 90 km/h ±5 %, ±2 % gain


def test_honest_counts_differ_by_one_segment_early_which_is_why_the_allowance_is_whole_units():
    """Early in a trip an HONEST OBU and the operator differ by one segment: both counters
    floor, each with its own gain error, and the operator's window starts at its first
    request minus one nominal segment, not at the OBU's session start. The ev-style allowance (0.25 s of the max rate) would be
    0.09 segments and refuse these honest vouchers; the whole-unit allowance (1) does not."""
    assert TOLL.max_units_per_second * TOLL.merchant_timing_allowance_s < 0.1
    diffs = []
    for seeds in [(1, 2), (5, 9), (11, 3), (42, 42), (3, 7)]:
        rig = Rig(device_seed=seeds[0], merchant_seed=seeds[1])
        for _ in range(10):
            out = rig.merchant.countersign(rig.tick())
            diffs.append(abs(out["deviceUnits"] - out["merchantUnits"]))
    assert max(diffs) == 1


def test_over_claim_beyond_tolerance_is_refused_meter_mismatch():
    """+3 segments at ~10 segments: allowed is 1 + 4.4 % × ~10 ≈ 1.4."""
    rig = Rig()
    for _ in range(9):
        rig.merchant.countersign(rig.tick())
    assert _code(lambda: rig.merchant.countersign(rig.tick(extra=3))) == "meter_mismatch"


def test_proportional_over_claim_late_in_the_trip_is_refused():
    """+8 % after 200 segments: allowed ≈ 1 + 4.4 % × 200 ≈ 9.8, claimed ≈ +16."""
    rig = Rig()
    for _ in range(199):
        rig.merchant.countersign(rig.tick())
    req = rig.tick()
    units = int(req.service["cumulativeUnits"] * 1.08)
    fields = {**req.service, "cumulativeUnits": units, "segmentId": units}
    bad = CountersignRequest(voucher={**req.voucher.model_dump(), "cumulativeAmount": TOLL.amount(units),
                                      "serviceRef": "0x" + TOLL.service_ref(fields).hex()},
                             profile="toll", service=fields, t0=req.t0)
    assert _code(lambda: rig.merchant.countersign(bad)) == "meter_mismatch"


def test_segment_id_that_is_not_the_count_is_refused_serviceRef_mismatch():
    rig = Rig()
    req = rig.tick()
    bad = CountersignRequest(voucher=req.voucher.model_dump(), profile="toll",
                             service={**req.service, "segmentId": req.service["segmentId"] + 5}, t0=req.t0)
    assert _code(lambda: rig.merchant.countersign(bad)) == "serviceRef_mismatch"


def test_an_ev_charging_merchant_refuses_toll_requests():
    rig = Rig()
    ev_merchant = Merchant(MerchantConfig(
        private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532, verifying_contract=CONTRACT,
        profile_id="ev_charging", allowed=["testclient"], gain_seed=1), clock=rig.mer_clock)
    assert _code(lambda: ev_merchant.countersign(rig.tick())) == "profile_mismatch"
