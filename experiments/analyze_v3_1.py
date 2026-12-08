"""v3.1 G5 analysis: P1, P2, P3, P6 from the G4 CSVs (P4 / P5 were analysed by their own scripts).

    python experiments/analyze_v3_1.py                      # live files in experiments/results
    python experiments/analyze_v3_1.py --results-dir <dry results> --out-dir <tmp>   # dry run

Inputs (every file matching, so a block split over two sessions is combined; `mode` must be `live`
unless --allow-dry):
  v31_P1_*.csv            one row per settled tick (runner_v3_1.py p1)
  v31_P2_*.csv            held ticks + one close row per profile (runner_v3_1.py p2)
  v31_P3_*.csv            one row per violation trial (p3_violations.py run); v31_P3_verify_*.json (D4)
  v31_P6_*.csv            sequential burst (runner_v3_1.py p6)
  v31_close_*.csv         the closes of P1 / P6
Outputs, experiments/analysis/v3_1_*:
  p1_latency.csv          latency (t4 - t0) per profile: n, mean, sd, 95 % CI, median, min, max;
                          sensor also from the voucher POST (latency_from_post_ms) and offer_ms
  p1_components.csv       mean per component per profile (signing, network, merchant, gateway pre-broadcast,
                          chain, receipt verify)
  p1_welch.csv            Welch test, each profile vs ev_charging_scaled: latency_ms and gasUsed
  p1_gas.csv              settle gasUsed, l1Fee, fee per profile
  p2.csv                  per profile: held ticks, refused, close gas, L1 fee, gas per tick, device ms per tick
  p3.csv                  per case: trials, first refusal layer:code counts, time to first refusal, time to the
                          planned code, matches with the expected layer, honest refusals
  p6.csv                  sequential burst: n, ok, latency, settlements per block, payments per second
  g5.json                 all of the above plus the file list, so every number in the report has a source
  p1_latency.png          latency per profile (box plot)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.analyze_v3 import describe, welch  # noqa: E402

CONTROL = "ev_charging_scaled"
COMPONENTS = ["signing_ms", "network_ms", "merchant_ms", "tls_handshake_ms", "gw_pre_broadcast_ms", "chain_ms",
              "t_receipt_verify_ms", "offer_ms", "t_reading_verify_ms"]


def load(res: Path, pattern: str, allow_dry: bool) -> tuple[pd.DataFrame, list[str]]:
    files = sorted(res.glob(pattern))
    if not files:
        return pd.DataFrame(), []
    d = pd.concat([pd.read_csv(f).assign(source=f.name) for f in files], ignore_index=True)
    if "mode" in d and not allow_dry:
        d = d[d["mode"] == "live"]
    return d, [f.name for f in files]


def fee(d: pd.DataFrame) -> pd.Series:
    l1 = pd.to_numeric(d.get("l1Fee"), errors="coerce").fillna(0)
    return pd.to_numeric(d["gasUsed"], errors="coerce") * pd.to_numeric(d["effectiveGasPrice"], errors="coerce") + l1


def p1(d: pd.DataFrame, out: Path, plots: bool) -> dict[str, Any]:
    d = d.copy()
    d["gw_pre_broadcast_ms"] = (d["t3"] - d["t2"]) * 1000.0
    d["chain_ms"] = (d["t4"] - d["t3"]) * 1000.0
    ok = d[d["status"] == "ok"]
    lat, comp, gas, wl = [], [], [], []
    for prof, g in ok.groupby("profile"):
        lat.append({"profile": prof, "measure": "latency_ms (t4 - t0)", **describe(g["latency_ms"])})
        if g["latency_from_post_ms"].notna().any() if "latency_from_post_ms" in g else False:
            lat.append({"profile": prof, "measure": "latency_from_post_ms (t4 - voucher POST)",
                        **describe(g["latency_from_post_ms"])})
        comp.append({"profile": prof, "n": len(g), **{c: g[c].astype(float).mean() for c in COMPONENTS if c in g}})
        gas.append({"profile": prof, "n": len(g), "gasUsed_mean": g["gasUsed"].mean(), "gasUsed_min": g["gasUsed"].min(),
                    "gasUsed_max": g["gasUsed"].max(), "l1Fee_median": pd.to_numeric(g["l1Fee"]).median(),
                    "fee_wei_median": fee(g).median(), "fee_wei_mean": fee(g).mean(),
                    # later settles only (nonce > 1): the first settle on a channel writes fresh storage
                    # (~112k gas) and would dominate a mean of 30
                    "later_n": int((g["nonce"] > 1).sum()), "later_gasUsed_mean": g.loc[g["nonce"] > 1, "gasUsed"].mean(),
                    "later_gasUsed_min": g.loc[g["nonce"] > 1, "gasUsed"].min(),
                    "later_gasUsed_max": g.loc[g["nonce"] > 1, "gasUsed"].max(),
                    "first_gasUsed": g.loc[g["nonce"] == 1, "gasUsed"].mean()})
    ctrl = ok[ok["profile"] == CONTROL]
    for prof, g in ok.groupby("profile"):
        if prof == CONTROL or ctrl.empty:
            continue
        for col in ("latency_ms", "gasUsed"):
            if len(g) > 1 and len(ctrl) > 1:
                wl.append({"profile": prof, "vs": CONTROL, "measure": col, **welch(ctrl[col], g[col])})
        gl, cl = g[g["nonce"] > 1], ctrl[ctrl["nonce"] > 1]
        if len(gl) > 1 and len(cl) > 1:
            wl.append({"profile": prof, "vs": CONTROL, "measure": "gasUsed (later settles, nonce > 1)",
                       **welch(cl["gasUsed"], gl["gasUsed"])})
    status = d.groupby(["profile", "status"]).size().unstack(fill_value=0)
    pd.DataFrame(lat).to_csv(out / "v3_1_p1_latency.csv", index=False)
    pd.DataFrame(comp).to_csv(out / "v3_1_p1_components.csv", index=False)
    pd.DataFrame(gas).to_csv(out / "v3_1_p1_gas.csv", index=False)
    pd.DataFrame(wl).to_csv(out / "v3_1_p1_welch.csv", index=False)
    if plots and not ok.empty:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        profs = sorted(ok["profile"].unique(), key=lambda p: (p != CONTROL, p))
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.boxplot([ok[ok["profile"] == p]["latency_ms"] / 1000 for p in profs], tick_labels=profs, showmeans=True)
        ax.set_ylabel("t4 - t0, s")
        ax.set_title("P1: settle per tick, latency per profile (Base Sepolia)")
        plt.setp(ax.get_xticklabels(), rotation=15)
        fig.tight_layout()
        fig.savefig(out / "v3_1_p1_latency.png", dpi=150)
    return {"latency": lat, "components": comp, "gas": gas, "welch": wl,
            "status_counts": {p: r.to_dict() for p, r in status.iterrows()}}


def p2(d: pd.DataFrame, out: Path) -> list[dict[str, Any]]:
    rows = []
    for prof, g in d.groupby("profile" if "profile" in d and d["profile"].notna().all() else "pair"):
        held = g[g["kind"] == "held"]
        close = g[g["kind"] == "closed"]
        cg = float(close["gasUsed"].iloc[0]) if len(close) else math.nan
        dev_ms = pd.to_numeric(held.get("signing_ms"), errors="coerce")
        rows.append({"profile": prof, "held": len(held), "refused_or_other": int(len(g) - len(held) - len(close)),
                     "closed": len(close), "close_gasUsed": cg,
                     "close_l1Fee": float(pd.to_numeric(close["l1Fee"]).iloc[0]) if len(close) else math.nan,
                     "close_fee_wei": float(fee(close).iloc[0]) if len(close) else math.nan,
                     "gas_per_tick": cg / len(held) if len(held) else math.nan,
                     "signing_ms_mean": dev_ms.mean(), "rtt_ms_mean": pd.to_numeric(held.get("rtt_ms"), errors="coerce").mean(),
                     "close_tx": close["txHash"].iloc[0] if len(close) else None})
    pd.DataFrame(rows).to_csv(out / "v3_1_p2.csv", index=False)
    return rows


def p3(d: pd.DataFrame, verify: list[dict[str, Any]], out: Path) -> dict[str, Any]:
    rows = []
    for case, g in d.groupby("case"):
        first = (g["first_refusal_layer"].astype(str) + ":" + g["first_refusal_code"].astype(str)).value_counts()
        rows.append({"case": case, "profile": g["profile"].iloc[0], "trials": len(g), "expected": g["expected"].iloc[0],
                     "refused_trials": int((g["outcome"] == "refused").sum()),
                     "first_refusal": "; ".join(f"{k} x{v}" for k, v in first.items()),
                     "first_refusal_t_s_mean": pd.to_numeric(g["first_refusal_t_s"], errors="coerce").mean(),
                     "first_refusal_t_s_min": pd.to_numeric(g["first_refusal_t_s"], errors="coerce").min(),
                     "first_refusal_t_s_max": pd.to_numeric(g["first_refusal_t_s"], errors="coerce").max(),
                     "planned_code_reached": int(g["planned_code_reached"].notna().sum()),
                     "planned_code_t_s_mean": pd.to_numeric(g["planned_code_t_s"], errors="coerce").mean(),
                     "matches_expected": int(g["matches_expected"].astype(str).str.lower().eq("true").sum()),
                     "honest_refused": int(pd.to_numeric(g["honest_refused"], errors="coerce").fillna(0).sum()),
                     "sensor_instance": "|".join(sorted(g["sensor_instance"].dropna().astype(str).unique()))
                     if "sensor_instance" in g else "",
                     "sensor_fault": "|".join(sorted(g["sensor_fault"].dropna().astype(str).unique()))
                     if "sensor_fault" in g else ""})
    pd.DataFrame(rows).to_csv(out / "v3_1_p3.csv", index=False)
    return {"cases": rows, "verify": verify}


def p6(d: pd.DataFrame, out: Path) -> dict[str, Any]:
    ok = d[d["status"] == "ok"]
    span = (ok["t0_wall"].max() + ok["latency_ms"].iloc[-1] / 1000.0 - ok["t0_wall"].min()) if len(ok) else math.nan
    per_block = ok.groupby("blockNumber").size()
    r = {"n": len(d), "ok": len(ok), **{f"latency_{k}": v for k, v in describe(ok["latency_ms"]).items()},
         "span_s": span, "payments_per_s": len(ok) / span if span else math.nan,
         "blocks": int(per_block.size), "settlements_per_block_mean": float(per_block.mean()) if len(per_block) else math.nan,
         "settlements_per_block_max": int(per_block.max()) if len(per_block) else 0}
    pd.DataFrame([r]).to_csv(out / "v3_1_p6.csv", index=False)
    return r


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 G5 analysis.")
    ap.add_argument("--results-dir", type=Path, default=REPO / "experiments" / "results")
    ap.add_argument("--out-dir", type=Path, default=REPO / "experiments" / "analysis")
    ap.add_argument("--allow-dry", action="store_true")
    ap.add_argument("--no-plots", action="store_true")
    a = ap.parse_args(argv)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"files": {}}
    d1, summary["files"]["P1"] = load(a.results_dir, "v31_P1_*.csv", a.allow_dry)
    if not d1.empty:
        summary["P1"] = p1(d1, a.out_dir, not a.no_plots)
    d2, summary["files"]["P2"] = load(a.results_dir, "v31_P2_*.csv", a.allow_dry)
    if not d2.empty:
        summary["P2"] = p2(d2, a.out_dir)
    d3, summary["files"]["P3"] = load(a.results_dir, "v31_P3_2*.csv", a.allow_dry)
    vf = sorted(a.results_dir.glob("v31_P3_verify_*.json"))
    verify = [json.loads(f.read_text(encoding="utf-8")) | {"file": f.name} for f in vf]
    for v in verify:
        v.pop("rows", None)
    if not d3.empty:
        summary["P3"] = p3(d3, verify, a.out_dir)
    d6, summary["files"]["P6"] = load(a.results_dir, "v31_P6_*.csv", a.allow_dry)
    if not d6.empty:
        summary["P6"] = p6(d6, a.out_dir)
    dc, summary["files"]["close"] = load(a.results_dir, "v31_close_*.csv", True)
    if not dc.empty:
        dc = dc[dc["kind"] == "closed"]
        summary["closes"] = [{"block": r["block"], "pair": r["pair"], "gasUsed": r["gasUsed"], "l1Fee": r["l1Fee"],
                              "txHash": r["txHash"]} for _, r in dc.iterrows()]
    (a.out_dir / "v3_1_g5.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    for k in ("P1", "P2", "P3", "P6"):
        print(f"{k}: {'analysed' if k in summary else 'no data'} ({len(summary['files'].get(k, []))} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
