"""What `t4` means in each Base Sepolia data set: before and after the Denim upgrade (read-only, files only).

    python experiments/denim_t4_check.py

Base Sepolia activated Denim on 2026-10-21 18:00 UTC (https://docs.base.org/upgrades/denim/200ms-blocks):
canonical 200 ms blocks instead of 2 s blocks, Flashblocks retired, header timestamps still whole seconds.
results-v1/v2 (2026-10-14/16) are before it, results-v3 (2026-12-01) and v3.1 (2026-12-02) after it.

`t4` is stamped by `gateway/relayer.py` when `wait_for_transaction_receipt` returns; `headAtReceipt` is
the first `eth_blockNumber` the gateway read after that (no clock involved). Per file this reports:
  - block period: (last − first block timestamp) / (last − first block number);
  - head_ge_block_pct: share of rows where the node's head had already reached the receipt's block
    at t4 (a receipt for a canonical block), vs a receipt ahead of the head (a pre-confirmation);
  - t4_before_block_ts_pct and median t4 − block timestamp (PC clock; post-Denim block timestamps
    are whole seconds shared by five blocks, so this one is coarse);
  - median t5 − t4 (t5 = 1 confirmation: head >= receipt block).
Output: experiments/analysis/v3_1_denim_t4_check.csv
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RES = REPO / "experiments" / "results"
DENIM_UTC = "2026-10-21T18:00:00Z"
FILES = [  # every Base Sepolia data set that recorded block timestamps, plus the v3/v3.1 settle files
    *sorted(RES.glob("cc_base-sepolia_k*_*.csv")),
    *sorted(RES.glob("rpc_base-sepolia_*.csv")),
    *sorted(RES.glob("e2_controlled_*.csv")), *sorted(RES.glob("e2_default_*.csv")),
    *sorted(RES.glob("v31_P1_*.csv")), *sorted(RES.glob("v31_P6_*.csv")),
]


def main() -> int:
    rows = []
    for f in FILES:
        d = pd.read_csv(f)
        if "status" in d:
            d = d[d["status"] == "ok"]
        need = {"t4", "blockNumber", "blockTimestamp"}
        if not need <= set(d.columns):
            continue
        x = d.dropna(subset=list(need))
        if len(x) < 2:
            continue
        span = x["blockNumber"].max() - x["blockNumber"].min()
        r = {"file": f.name, "n": len(x),
             "first_block_utc": pd.to_datetime(x["blockTimestamp"].min(), unit="s", utc=True).isoformat(),
             "block_period_s": (x["blockTimestamp"].max() - x["blockTimestamp"].min()) / span if span else None,
             "t4_minus_block_ts_median_s": float((x["t4"] - x["blockTimestamp"]).median()),
             "t4_before_block_ts_pct": 100 * float((x["t4"] < x["blockTimestamp"]).mean())}
        if "headAtReceipt" in x and x["headAtReceipt"].notna().any():
            h = x.dropna(subset=["headAtReceipt"])
            r["head_ge_block_pct"] = 100 * float((h["headAtReceipt"] >= h["blockNumber"]).mean())
        if "t5" in x and x["t5"].notna().any():
            r["t5_minus_t4_median_ms"] = 1000 * float((x["t5"] - x["t4"]).dropna().median())
        r["vs_denim"] = "after" if r["first_block_utc"] >= DENIM_UTC.replace("Z", "+00:00") else "before"
        rows.append(r)
    df = pd.DataFrame(rows)
    out = REPO / "experiments" / "analysis" / "v3_1_denim_t4_check.csv"
    df.to_csv(out, index=False)
    with pd.option_context("display.width", 220, "display.max_columns", 20):
        print(df.to_string(index=False))
    print(f"wrote {out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
