"""v3.1, docs/ai_errors.md #40: did any v3 HELD voucher carry cumulativeAmount above its channel's deposit?

    python experiments/check_ai40_deposit.py

Read-only. Reads the results-v3 CSVs that contain hold-path vouchers, and each channel's
`deposit` and `paid` from the v3 contract on Base Sepolia (`eth_call` via the repo .env's
RPC_URL, never printed). No file under experiments/results is written or modified.

How the held amount is known per file:
  e3_v3_*.csv             `cumulativeAmount` per held row (device/run_channel.py --csv), channel column.
  e4_live_*.csv           claimed (forged) and honest vouchers in mWh; amount = paid + units x price
                          (ev_charging_scaled, 1.4e12 wei/kWh). One aged channel: the V3 channel of
                          e2_channels.json (docs/measurements.md, E4 live). `paid` = today's on-chain
                          value: no settle went to that channel after the hold-only sweep (the sweep
                          ran last on it, docs/decisions.md order rule).
  e4_livefresh_*.csv      same, one fresh channel per trial (paid = 0 on chain).
  e2_delay_*_*.csv        `meter_units_last` (mWh, the last voucher of each 3-voucher session); amount
                          = paid + units x price.
The amount used is an UPPER bound for e4/e2_delay (the largest voucher of the trial, refused ones
included), so "none above the deposit" is conservative.
Not applicable (settle path, no held vouchers): e2_controlled/default/truedefault/V3cc, e1, v3_smoke.
Output: experiments/analysis/v3_1_ai40_check.json
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from web3 import Web3  # noqa: E402

from scripts.e2e_m1 import load_env  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

RES = REPO / "experiments" / "results"
CONTRACT = "0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8"
ABI = [{"type": "function", "name": "channels", "stateMutability": "view", "inputs": [{"name": "", "type": "address"}],
        "outputs": [{"name": n, "type": t} for n, t in (
            ("device", "address"), ("gateway", "address"), ("merchant", "address"), ("funder", "address"),
            ("deposit", "uint256"), ("paid", "uint256"), ("nonce", "uint256"), ("closed", "bool"),
            ("payout", "address"))]}]


def main() -> int:
    env = load_env(REPO / ".env")
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    assert w3.eth.chain_id == 84532
    c = w3.eth.contract(address=CONTRACT, abi=ABI)
    cache: dict[str, tuple[int, int]] = {}

    def chan(addr: str) -> tuple[int, int]:
        addr = Web3.to_checksum_address(addr)
        if addr not in cache:
            import time

            for attempt in range(6):  # public node: transient disconnects
                try:
                    t = c.functions.channels(addr).call()
                    break
                except Exception:  # noqa: BLE001
                    if attempt == 5:
                        raise
                    time.sleep(2 * 2**attempt)
            cache[addr] = (int(t[4]), int(t[5]))
        return cache[addr]

    price = get_profile("ev_charging_scaled")
    amount = lambda units: int(units) * price.price_wei // price.price_per_units  # noqa: E731
    v3_channel = json.loads((RES / "e2_channels.json").read_text(encoding="utf-8"))["channels"]["V3"]
    files, above, examined = {}, [], 0

    def check(fname: str, channel: str, held_amount: int, what: str) -> None:
        nonlocal examined
        dep, paid = chan(channel)
        examined += 1
        files[fname]["vouchers"] += 1
        files[fname]["max_ratio_to_deposit"] = max(files[fname]["max_ratio_to_deposit"], held_amount / dep)
        if held_amount > dep:
            above.append({"file": fname, "channel": channel, "amount": held_amount, "deposit": dep, "what": what})

    for f in sorted(RES.glob("e3_v3_*.csv")):
        files[f.name] = {"vouchers": 0, "max_ratio_to_deposit": 0.0, "source": "cumulativeAmount, kind=held"}
        for r in csv.DictReader(f.open(encoding="utf-8")):
            if r["kind"] == "held":
                check(f.name, r["channel"], int(r["cumulativeAmount"]), f"nonce {r['nonce']}")
    for f in sorted(RES.glob("e4_live*_*.csv")):
        fresh = "livefresh" in f.name
        files[f.name] = {"vouchers": 0, "max_ratio_to_deposit": 0.0,
                         "source": "paid + claimed_units x price (upper bound per trial)"}
        for r in csv.DictReader(f.open(encoding="utf-8")):
            ch = r["channel"] if fresh else v3_channel
            units = max(int(float(r["claimed_units"] or 0)), int(float(r["meter_units"] or 0)))
            check(f.name, ch, chan(ch)[1] + amount(units), f"+{r['size_pct']}% {r['position']} rep {r['rep']}")
    for f in sorted(RES.glob("e2_delay_*_2026*.csv")):
        files[f.name] = {"vouchers": 0, "max_ratio_to_deposit": 0.0,
                         "source": "paid + meter_units_last x price (last voucher of the session)"}
        for r in csv.DictReader(f.open(encoding="utf-8")):
            check(f.name, r["channel"], chan(r["channel"])[1] + amount(int(float(r["meter_units_last"]))),
                  f"{r['kind']} delay {r['delay_ms']} session {r['session']}")
    out = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "contract": CONTRACT,
           "question": "docs/ai_errors.md #40: any results-v3 held voucher above its channel deposit?",
           "vouchers_or_trials_examined": examined, "above_deposit": len(above), "cases": above,
           "files": files, "channels_read": {k: {"deposit": v[0], "paid": v[1]} for k, v in cache.items()},
           "not_applicable": ["e2_controlled_*", "e2_default_*", "e2_truedefault_*", "e2_controlled_V3cc_*",
                              "e1_*", "v3_smoke/*: settle path, no held vouchers"]}
    path = REPO / "experiments" / "analysis" / "v3_1_ai40_check.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    for k, v in files.items():
        print(f"  {k:45} {v['vouchers']:4d} checked, max amount/deposit {v['max_ratio_to_deposit']:.3f}")
    print(f"above the deposit: {len(above)} of {examined}; wrote {path.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
