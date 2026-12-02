"""v3.1 P5: gateway work per voucher, single-sig path, v2 3-of-3 path and v3 path in ONE run.

    python experiments/p5_throughput.py [--n 1000]

Fixes the "different days" caveat of the gateway-work table: results-v2 measured the
single-sig and 3-of-3 paths (`throughput.py --part gateway`, throughput_gateway.csv) and v3 E5
the v3 path (`--part gateway_v3`, throughput_gateway_v3.csv) on different days. Here the same
process calls `throughput.gateway(n)` and then `throughput.gateway_v3(n)`, unchanged, one
after the other, on one core of the gateway laptop. Nothing else may run on the machine.

`throughput.py --part gateway` is NOT used: it overwrites results-v2's throughput_gateway.csv.
Outputs (new files only):
  experiments/analysis/v3_1_p5_gateway.csv     per-step summary of both parts (mean, median, std, ci95, n)
  experiments/analysis/v3_1_p5_raw.csv         every timed voucher, both parts
  experiments/analysis/v3_1_p5.json            vouchers/s per path, machine, time, git commit
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "experiments", REPO_ROOT / "gateway"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pandas as pd  # noqa: E402

import throughput  # noqa: E402

OUT = REPO_ROOT / "experiments" / "analysis"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 P5: gateway work, three paths, one run.")
    ap.add_argument("--n", type=int, default=1000)
    a = ap.parse_args(argv)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    v2 = throughput.gateway(a.n)  # single-sig (1of1) and v2 3-of-3 (3of3) paths
    v3 = throughput.gateway_v3(a.n)  # v3 path by component
    rows = []
    for part, df in (("v2_paths", v2), ("v3_path", v3)):
        summ = df.agg(["mean", "median", "std"]).T
        summ["ci95"] = [throughput.ci95(df[c].tolist()) for c in summ.index]
        summ["n"] = len(df)
        summ.insert(0, "part", part)
        rows.append(summ)
    pd.concat(rows).to_csv(OUT / "v3_1_p5_gateway.csv", index_label="step", float_format="%.4f")
    raw = pd.concat([v2.add_prefix("v2part_"), v3.add_prefix("v3part_")], axis=1)
    raw.to_csv(OUT / "v3_1_p5_raw.csv", index_label="i", float_format="%.5f")
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                            text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO_ROOT,
                                capture_output=True, text=True).stdout.strip())
    meta = {"started_utc": started, "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "n": a.n,
            "commit": commit + ("-dirty" if dirty else ""),
            "machine": f"gateway laptop ({platform.system()} {platform.release()}, {platform.processor()}), "
                       "one core, perf_counter_ns, pure-Python ECDSA (no coincurve)",
            "ms_per_voucher": {"single_sig_path": float(v2["path_1of1_ms"].mean()),
                               "v2_3of3_path": float(v2["path_3of3_ms"].mean()),
                               "v3_base_path": float(v3["base_ms"].mean()),
                               "v3_gateway_path": float(v3["gateway_v3_ms"].mean())},
            }
    meta["vouchers_per_s"] = {k: 1000 / v for k, v in meta["ms_per_voucher"].items()}
    (OUT / "v3_1_p5.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print("\n" + json.dumps(meta["vouchers_per_s"], indent=2))
    print("wrote experiments/analysis/v3_1_p5_gateway.csv, v3_1_p5_raw.csv, v3_1_p5.json", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
