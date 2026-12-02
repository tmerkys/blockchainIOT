"""Honest multi-session channels on counter profiles (toll, agent): the live P1 shape.

P1 runs 10 sessions of 3 vouchers on ONE channel per profile (random 2-4 s gaps, at least one tick
+ 1 s between sessions; every new session's baseline is the amount already owed). The attestor
compares channel totals; it used to floor each SESSION's reading and sum the floors, losing up to
one unit per session, so after 2-3 sessions an honest device was refused (`meter_mismatch`, device
4 vs operator 2) in the anvil dry run (ai_errors #46). It now sums exact readings and floors only
the channel total.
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

from merchant.service import CountersignRequest, Merchant, MerchantConfig  # noqa: E402
from sensor import KwhMeter  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
CONTRACT = "0x00000000000000000000000000000000000000cD"
PAYOUT = "0x00000000000000000000000000000000000000Ee"


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def run_channel(profile_id: str, device_seed: int, merchant_seed: int, sessions: int = 10, per: int = 3):
    p = get_profile(profile_id)
    rng = random.Random(device_seed * 1000 + merchant_seed)
    dev, mer = Clock(1_800_000_000.0), Clock(1_800_000_000.0)
    merchant = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                       verifying_contract=CONTRACT, profile_id=profile_id, allowed=["testclient"],
                                       gain_seed=merchant_seed), clock=mer)
    nonce, owed, outs = 0, 0, []
    for s in range(sessions):
        meter = KwhMeter.from_profile(p, seed=device_seed + s)
        meter.time_fn, meter.sleep_fn = dev, dev.sleep
        meter.start_session(f"session-{s}")
        baseline = owed
        for run in range(per):
            if run > 0:  # as device/run_batch.py: the gap comes BETWEEN runs, not before the first
                dev.t += rng.uniform(2.0, 4.0)
            ev = meter.tick()
            nonce += 1
            fields = {"sessionId": ev.session_id, "cumulativeUnits": ev.cumulative_mwh, "timestamp": ev.timestamp,
                      **p.service_extras(ev.cumulative_mwh)}
            amount = baseline + p.amount(ev.cumulative_mwh)
            req = CountersignRequest(
                voucher={"channel": CHANNEL, "nonce": nonce, "cumulativeAmount": amount,
                         "serviceRef": "0x" + p.service_ref(fields).hex(), "deadline": int(dev.t) + 300},
                profile=profile_id, service=fields, t0=dev.t)
            mer.t = dev.t + rng.uniform(0.02, 0.2)
            outs.append(merchant.countersign(req))  # raises MerchantRefused on a false refusal
            owed = amount
        dev.t += p.simulator.tick_seconds + 1.0 + rng.uniform(0.0, 20.0)  # between sessions (other profiles)
    return outs


@pytest.mark.parametrize("profile_id", ["toll_scaled", "agent_compute_scaled"])
@pytest.mark.parametrize("device_seed,merchant_seed", [(1, 2), (5, 9), (11, 3), (42, 42), (3, 7), (8, 1)])
def test_honest_ten_session_channel_is_never_refused(profile_id, device_seed, merchant_seed):
    outs = run_channel(profile_id, device_seed, merchant_seed)
    assert len(outs) == 30


@pytest.mark.parametrize("profile_id", ["toll_scaled", "agent_compute_scaled"])
def test_one_extra_unit_per_session_is_still_refused(profile_id):
    """Session farming (#15): a device claiming one unit more in every new session. The under-claim
    slack per finished session must not help it: over-claims stay bounded at channel level."""
    from merchant.service import MerchantRefused

    p = get_profile(profile_id)
    dev, mer = Clock(1_800_000_000.0), Clock(1_800_000_000.0)
    merchant = Merchant(MerchantConfig(private_key=Account.create().key.hex(), payout=PAYOUT, chain_id=84532,
                                       verifying_contract=CONTRACT, profile_id=profile_id, allowed=["testclient"],
                                       gain_seed=4), clock=mer)
    nonce, owed = 0, 0
    with pytest.raises(MerchantRefused, match="meter_mismatch"):
        for s in range(10):
            meter = KwhMeter.from_profile(p, seed=s)
            meter.time_fn, meter.sleep_fn = dev, dev.sleep
            meter.start_session(f"farm-{s}")
            ev = meter.tick()
            units = ev.cumulative_mwh + 1  # one unit more than served, every session
            fields = {"sessionId": ev.session_id, "cumulativeUnits": units, "timestamp": ev.timestamp,
                      **p.service_extras(units)}
            amount = owed + p.amount(units)
            nonce += 1
            mer.t = dev.t + 0.05
            merchant.countersign(CountersignRequest(
                voucher={"channel": CHANNEL, "nonce": nonce, "cumulativeAmount": amount,
                         "serviceRef": "0x" + p.service_ref(fields).hex(), "deadline": int(dev.t) + 300},
                profile=profile_id, service=fields, t0=dev.t))
            owed = amount
            dev.t += p.simulator.tick_seconds + 1.0
