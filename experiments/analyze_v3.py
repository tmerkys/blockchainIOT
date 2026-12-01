"""v3 experiment-day statistics (E2, E3, E4) -> experiments/analysis/v3_*.csv.

    python experiments/analyze_v3.py

Reads only the day's raw files in experiments/results/ (never results-v1/v2 outputs) and
writes one CSV per table of docs/report_v3.md, so every reported number has a file behind it:

  v3_e2_latency.csv     per WiFi setting x variant: latency_ms and latency_ms + t_receipt_verify_ms
                        (n, mean, SD, 95 % CI half-width and bounds, median, min, max)
  v3_e2_components.csv  per WiFi setting x variant x component, same statistics
  v3_e2_welch.csv       Welch t-tests (difference b - a, its 95 % Welch CI, t, df, p)
  v3_e2_network.csv     network_ms distribution (median, p90, max, spikes > 100 ms), all rows and
                        first-voucher rows, per WiFi setting x variant
  v3_e2_first_voucher.csv  false meter_mismatch counts, first voucher vs later, with exact
                        (Clopper-Pearson) 95 % upper bounds
  v3_e3_components.csv  E3 v3 hold-path per-voucher components
  v3_e4_live_fresh.csv  E4 live, fresh channel per trial: layer counts per size x position
                        (only if an e4_livefresh_*.csv exists)

"±" convention (same as experiments/analyze.py `describe` and every earlier summary): the 95 %
confidence-interval HALF-WIDTH of the mean, t-distribution, t(0.975, n-1) * SD / sqrt(n). It is
not the SD; the SD is reported in its own column.

Components (ms), all durations on ONE clock, so no clock-offset term enters:
  signing_ms           device: t1 - t0 (sensor event -> voucher signed), Pi clock
  network_ms           both network legs: device round trip - gateway's (t6 - t2)
  merchant_ms          gateway -> merchant countersign round trip (v3 only), gateway clock
  tls_handshake_ms     device -> gateway TLS handshake, first request of a session only (V2, V3)
  gw_pre_broadcast_ms  t3 - t2, gateway clock: verify, policy, merchant, build, broadcast
  chain_ms             t4 - t3, gateway clock: broadcast -> receipt
  t_receipt_verify_ms  device: verify the gateway's signed receipt (V3)
  cpu_countersign_ms   V0 only: the legacy device-side merchant countersign (CPU time)
Gateway receipt SIGNING is not recorded per row by run_batch (E2); it comes from E3's per-voucher
`receipt_sign_ms` (same gateway code, hold path) and E5's isolated benchmark.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

REPO = Path(__file__).resolve().parent.parent
RES = REPO / "experiments" / "results"
OUT = REPO / "experiments" / "analysis"

E2_FILES = {
    "controlled": "e2_controlled_V0-V1-V2-V3_20261201T145001Z-737839.csv",
    "default": "e2_default_V0-V3_20261201T145926Z-474d3f.csv",
    "controlled_cc": "e2_controlled_V3cc_20261201T150422Z-2d6d05.csv",
    # truly default Pi config (power saving on AND governor ondemand), V3 only, fresh channel
    "truedefault": "e2_truedefault_V3_20261201T205743Z-658765.csv",
}
E3_FILE = "e3_v3_20261201T143539Z.csv"
SPIKE_MS = 100.0
COMPONENTS = ["signing_ms", "network_ms", "merchant_ms", "tls_handshake_ms", "gw_pre_broadcast_ms",
              "chain_ms", "t_receipt_verify_ms", "cpu_countersign_ms"]


def describe(x: pd.Series) -> dict[str, float]:
    x = x.dropna().astype(float)
    n = len(x)
    sd = x.std(ddof=1) if n > 1 else math.nan
    half = stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n) if n > 1 else math.nan
    return {"n": n, "mean": x.mean() if n else math.nan, "sd": sd, "ci95_half": half,
            "ci_low": x.mean() - half if n > 1 else math.nan, "ci_high": x.mean() + half if n > 1 else math.nan,
            "median": x.median() if n else math.nan, "min": x.min() if n else math.nan,
            "max": x.max() if n else math.nan}


def welch(a: pd.Series, b: pd.Series) -> dict[str, float]:
    """b - a, Welch t-test and the Welch-Satterthwaite 95 % CI of the difference."""
    a, b = a.dropna().astype(float), b.dropna().astype(float)
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    se = math.sqrt(va + vb)
    df = (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    diff = b.mean() - a.mean()
    half = stats.t.ppf(0.975, df) * se
    res = stats.ttest_ind(b, a, equal_var=False)
    return {"n_a": len(a), "n_b": len(b), "mean_a": a.mean(), "mean_b": b.mean(), "diff_b_minus_a": diff,
            "diff_ci_low": diff - half, "diff_ci_high": diff + half, "t": res.statistic, "df": df, "p": res.pvalue}


def cp_upper(k: int, n: int, conf: float = 0.95) -> float:
    """Exact (Clopper-Pearson) one-sided upper bound; for k = 0 it is 1 - (1 - conf)^(1/n)."""
    if n == 0:
        return math.nan
    return 1.0 if k >= n else float(stats.beta.ppf(conf, k + 1, n - k))


def load_e2() -> pd.DataFrame:
    frames = []
    for key, name in E2_FILES.items():
        d = pd.read_csv(RES / name)
        d["source"] = name
        d["wifi"] = "controlled" if key.startswith("controlled") else key
        frames.append(d)
    d = pd.concat(frames, ignore_index=True)
    d["gw_pre_broadcast_ms"] = (d["t3"] - d["t2"]) * 1000.0
    d["chain_ms"] = (d["t4"] - d["t3"]) * 1000.0
    d["latency_plus_verify_ms"] = d["latency_ms"] + d["t_receipt_verify_ms"]
    d["first"] = d["run"] == 1
    return d


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    d = load_e2()
    groups = [(w, v) for w in ("controlled", "default", "truedefault") for v in ("V0", "V1", "V2", "V3", "V3cc")
              if len(d[(d.wifi == w) & (d.variant == v)])]

    def sel(w: str, v: str) -> pd.DataFrame:
        return d[(d.wifi == w) & (d.variant == v) & (d.status == "ok")]

    # --- latency ---------------------------------------------------------------------------------
    rows = []
    for w, v in groups:
        g = sel(w, v)
        for metric in ("latency_ms", "latency_plus_verify_ms"):
            if g[metric].notna().any():
                rows.append({"wifi": w, "variant": v, "metric": metric, **describe(g[metric]),
                             "source": g["source"].iloc[0]})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_latency.csv", index=False, float_format="%.3f")

    # --- components ------------------------------------------------------------------------------
    rows = []
    for w, v in groups:
        g = sel(w, v)
        for c in COMPONENTS:
            x = g.loc[g["first"], c] if c == "tls_handshake_ms" else g[c]
            if c == "cpu_countersign_ms" and v != "V0":
                continue
            if x.notna().any():
                rows.append({"wifi": w, "variant": v, "component": c, **describe(x), "source": g["source"].iloc[0]})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_components.csv", index=False, float_format="%.3f")

    # --- Welch -----------------------------------------------------------------------------------
    rows = []
    metrics = ["latency_ms", "signing_ms", "network_ms", "gw_pre_broadcast_ms", "chain_ms"]
    pairs = [("controlled", "V0", "V1"), ("controlled", "V1", "V2"), ("controlled", "V2", "V3"),
             ("controlled", "V0", "V3"), ("default", "V0", "V3")]
    for w, a, b in pairs:
        for m in metrics + (["merchant_ms"] if a != "V0" else []):
            rows.append({"wifi": w, "a": a, "b": b, "metric": m, **welch(sel(w, a)[m], sel(w, b)[m])})
    for m in ["latency_ms", "latency_plus_verify_ms", "signing_ms", "t_receipt_verify_ms", "network_ms",
              "merchant_ms", "gw_pre_broadcast_ms", "chain_ms"]:
        rows.append({"wifi": "controlled", "a": "V3", "b": "V3cc", "metric": m,
                     **welch(sel("controlled", "V3")[m], sel("controlled", "V3cc")[m])})
    # the same variant across WiFi settings (default - controlled)
    for b_wifi, v in (("default", "V0"), ("default", "V3"), ("truedefault", "V3")):
        for m in ("latency_ms", "network_ms", "signing_ms", "t_receipt_verify_ms") if v == "V3" else ("latency_ms", "network_ms"):
            rows.append({"wifi": f"{b_wifi}-vs-controlled", "a": f"{v} controlled", "b": f"{v} {b_wifi}", "metric": m,
                         **welch(sel("controlled", v)[m], sel(b_wifi, v)[m])})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_welch.csv", index=False, float_format="%.4g")

    # --- network distribution (step 3) ------------------------------------------------------------
    rows = []
    for w, v in groups:
        g = sel(w, v)
        for scope, x in (("all", g["network_ms"]), ("first_voucher", g.loc[g["first"], "network_ms"]),
                         ("later", g.loc[~g["first"], "network_ms"])):
            x = x.dropna()
            rows.append({"wifi": w, "variant": v, "scope": scope, "n": len(x), "median": x.median(),
                         "p90": float(np.percentile(x, 90)), "max": x.max(), "min": x.min(),
                         f"spikes_gt_{int(SPIKE_MS)}ms": int((x > SPIKE_MS).sum()),
                         "wifiPowersave": "/".join(sorted(g["wifiPowersave"].astype(str).unique())),
                         "source": g["source"].iloc[0]})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_network.csv", index=False, float_format="%.3f")

    # --- first-voucher false meter_mismatch ------------------------------------------------------
    rows = []
    for w, v in groups:
        g = d[(d.wifi == w) & (d.variant == v)]
        honest_merchant = v != "V0"  # V0 has no merchant meter (legacy device-side countersign)
        for scope, x in (("first_voucher", g[g["first"]]), ("later", g[~g["first"]])):
            k = int(((x["status"] == "refused") & (x["reject_code"] == "meter_mismatch")).sum())
            n = len(x)
            rows.append({"wifi": w, "variant": v, "scope": scope, "merchant_meter": honest_merchant, "n": n,
                         "false_meter_mismatch": k if honest_merchant else None,
                         "upper95_one_sided": cp_upper(k, n, 0.95) if honest_merchant else None,
                         "upper97_5_one_sided(=two-sided 95% CP)": cp_upper(k, n, 0.975) if honest_merchant else None,
                         "statuses": "/".join(sorted(x["status"].astype(str).unique())),
                         "source": g["source"].iloc[0]})
    fv = pd.DataFrame(rows)
    # pooled over the variants that have a merchant meter
    for w in ("controlled", "default", "truedefault"):
        for scope in ("first_voucher", "later"):
            s = fv[(fv.wifi == w) & (fv.scope == scope) & (fv.merchant_meter)]
            k, n = int(s["false_meter_mismatch"].sum()), int(s["n"].sum())
            fv.loc[len(fv)] = {"wifi": w, "variant": "+".join(s["variant"]), "scope": scope, "merchant_meter": True,
                               "n": n, "false_meter_mismatch": k, "upper95_one_sided": cp_upper(k, n, 0.95),
                               "upper97_5_one_sided(=two-sided 95% CP)": cp_upper(k, n, 0.975),
                               "statuses": "pooled", "source": "pooled"}
    fv.to_csv(OUT / "v3_e2_first_voucher.csv", index=False, float_format="%.4f")

    # --- E3 v3 components ------------------------------------------------------------------------
    e3 = pd.read_csv(RES / E3_FILE)
    held = e3[e3["kind"] == "held"]
    rows = [{"component": c, **describe(held[c]), "source": E3_FILE}
            for c in ("signing_ms", "rtt_ms", "merchant_ms", "receipt_sign_ms", "t_receipt_verify_ms")]
    pd.DataFrame(rows).to_csv(OUT / "v3_e3_components.csv", index=False, float_format="%.3f")

    # --- E4 live, fresh channel per trial --------------------------------------------------------
    fresh = sorted(RES.glob("e4_livefresh_*.csv"))
    if fresh:
        e4 = pd.concat([pd.read_csv(f).assign(source=f.name) for f in fresh], ignore_index=True)
        t = (e4.groupby(["size_pct", "position", "layer"]).size().unstack(fill_value=0).reset_index())
        t["source"] = ",".join(f.name for f in fresh)
        t.to_csv(OUT / "v3_e4_live_fresh.csv", index=False)
    overhead(d)
    delay_injection()
    economics()
    print("wrote", ", ".join(sorted(p.name for p in OUT.glob("v3_*.csv"))))
    return 0


def linear_combo(terms: list[tuple[int, pd.Series]]) -> dict[str, float]:
    """Sum of +/- independent sample means, 95 % CI with Welch-Satterthwaite df."""
    est, var, denom = 0.0, 0.0, 0.0
    for sign, x in terms:
        x = x.dropna().astype(float)
        v = x.var(ddof=1) / len(x)
        est += sign * x.mean()
        var += v
        denom += v**2 / (len(x) - 1)
    df = var**2 / denom
    half = stats.t.ppf(0.975, df) * math.sqrt(var)
    return {"estimate": est, "ci_low": est - half, "ci_high": est + half, "ci95_half": half, "df": df}


def overhead(d: pd.DataFrame) -> None:
    """Spec E2 step 2: v3's overhead estimated from its components, next to the end-to-end Welch.

    Inside latency_ms (t0 -> t4, the gateway's post-t4 work t4..t6 removed): v3 adds the gateway ->
    merchant round trip (merchant_ms, between t2 and t3) and removes v2's on-device merchant
    countersign (cpu_countersign_ms, between t1 and the send). Gateway receipt SIGNING runs after
    t4 (gateway/relayer.py signs once the receipt is in), so it is NOT inside latency_ms; it and the
    device's receipt verification are added in the "until the device knows" rows. Receipt signing
    comes from E3 (same gateway code, n = 200), because E2 rows do not record it.
    """
    e3 = pd.read_csv(RES / E3_FILE)
    sign = e3.loc[e3["kind"] == "held", "receipt_sign_ms"]
    rows = []
    for w in ("controlled", "default"):
        v3 = d[(d.wifi == w) & (d.variant == "V3") & (d.status == "ok")]
        v0 = d[(d.wifi == w) & (d.variant == "V0") & (d.status == "ok")]
        if v3.empty or v0.empty:
            continue
        combos = {
            "inside latency_ms: merchant_ms(V3) - cpu_countersign_ms(V0)":
                [(1, v3["merchant_ms"]), (-1, v0["cpu_countersign_ms"])],
            "post-t4 work added: + receipt_sign_ms(E3)":
                [(1, v3["merchant_ms"]), (-1, v0["cpu_countersign_ms"]), (1, sign)],
            "until the device knows: + receipt_sign_ms(E3) + t_receipt_verify_ms(V3)":
                [(1, v3["merchant_ms"]), (-1, v0["cpu_countersign_ms"]), (1, sign), (1, v3["t_receipt_verify_ms"])],
        }
        for name, terms in combos.items():
            rows.append({"wifi": w, "kind": "component estimate", "quantity": name, **linear_combo(terms)})
        res = welch(v0["latency_ms"], v3["latency_ms"])
        rows.append({"wifi": w, "kind": "end-to-end Welch", "quantity": "latency_ms(V3) - latency_ms(V0)",
                     "estimate": res["diff_b_minus_a"], "ci_low": res["diff_ci_low"], "ci_high": res["diff_ci_high"],
                     "ci95_half": (res["diff_ci_high"] - res["diff_ci_low"]) / 2, "df": res["df"]})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_overhead.csv", index=False, float_format="%.3f")


def delay_injection() -> None:
    """First-request delay injection (experiments/e2_delay_run.py): false meter_mismatch per delay.

    Fresh trials = one merchant-fresh channel per session (independent); exact two-sided 95 %
    Clopper-Pearson interval per level. The aged run is sequential on one channel (cumulative by
    design) and is summarised per session, with the merchant's shortfall and allowance parsed from
    the refusal text.
    """
    import re

    fresh = sorted(RES.glob("e2_delay_fresh_*.csv"))
    if not fresh:
        return
    f = pd.concat([pd.read_csv(x).assign(source=x.name) for x in fresh], ignore_index=True)
    rows = []
    for delay, g in f.groupby("delay_ms"):
        k, n = int(g["refused_at"].notna().sum()), len(g)
        lo = 0.0 if k == 0 else float(stats.beta.ppf(0.025, k, n - k + 1))
        hi = 1.0 if k == n else float(stats.beta.ppf(0.975, k + 1, n - k))
        rows.append({"delay_ms": delay, "n": n, "refused": k, "rate": k / n, "ci95_low": lo, "ci95_high": hi,
                     "refused_at_voucher_2": int((g["refused_at"] == 2).sum()),
                     "first_rtt_ms_median": g["first_rtt_ms"].median(),
                     "source": ",".join(sorted(g["source"].unique()))})
    pd.DataFrame(rows).to_csv(OUT / "v3_e2_delay.csv", index=False, float_format="%.4f")

    def parse(text: str) -> tuple:
        m = re.search(r"device (\d+) mWh vs merchant (\d+) mWh: differs by \+?(-?\d+), allowed ±(\d+)", str(text))
        return (int(m.group(3)), int(m.group(4)), int(m.group(1))) if m else (None, None, None)

    aged = sorted(RES.glob("e2_delay_aged_*.csv"))
    if aged:
        a = pd.concat([pd.read_csv(x).assign(source=x.name) for x in aged], ignore_index=True)
        a[["shortfall_mwh", "allowed_mwh", "device_channel_total_mwh"]] = a["reason"].apply(lambda t: pd.Series(parse(t)))
        a[["session", "delay_ms", "channel", "outcomes", "refused_at", "shortfall_mwh", "allowed_mwh",
           "device_channel_total_mwh", "first_rtt_ms", "source"]].to_csv(OUT / "v3_e2_delay_aged.csv", index=False)
    refused = f[f["refused_at"].notna()].copy()
    if not refused.empty:
        refused[["shortfall_mwh", "allowed_mwh", "device_channel_total_mwh"]] = refused["reason"].apply(
            lambda t: pd.Series(parse(t)))
        refused[["delay_ms", "channel", "shortfall_mwh", "allowed_mwh", "device_channel_total_mwh", "source"]].to_csv(
            OUT / "v3_e2_delay_refusals.csv", index=False)


# v3 - v2 gas on REAL Base Sepolia transactions (docs/measurements.md, session v3-E1:
# experiments/results/e1_base-sepolia_20261130T173514Z-300acc.csv vs costs.py MEASURED_BY_VERSION["v2"]).
E1_DELTA = {"settle": 77_909 - 77_290, "open (later channel)": 178_868 - 149_967,
            "close (only settlement)": 127_515 - 143_590}


def economics() -> None:
    """Spec E section 7: the smallest tick value whose fee is <= 1 %, v2 vs v3.

    Prices, ETH/EUR and Base's L1 data fees are the pinned 2026-10-14 median values
    (experiments/analysis/costs_2026-10-14.csv/.json); v3 gas = that table's gas + the E1 delta
    measured on real transactions. The L1 data fee is kept at the v2 value: settle calldata is
    unchanged in v3 (same Voucher, three signatures); open's is longer in v3 (consent, payout,
    deadline), so open's L1 fee is understated, by a term that is ~0.15 % of Base's open cost.
    """
    costs = pd.read_csv(OUT / "costs_2026-10-14.csv")
    eur = __import__("json").loads((OUT / "costs_2026-10-14.json").read_text(encoding="utf-8"))["eth_eur"]
    med = costs[costs.price_stat == "median"].set_index(["chain", "operation"])
    rows = []
    for chain in ("base-mainnet", "eth-mainnet"):
        for version in ("v2", "v3"):
            def fee(op: str) -> tuple[float, float]:
                r = med.loc[(chain, op)]
                gas = r["gas"] + (E1_DELTA[op] if version == "v3" else 0)
                return gas, gas * r["gas_price_wei"] + r["l1_fee_wei"]
            s_gas, s_fee = fee("settle")
            o_gas, o_fee = fee("open (later channel)")
            c_gas, c_fee = fee("close (only settlement)")
            for scheme, gas, wei in (("settle every tick", s_gas, s_fee),
                                     ("channel 200 ticks: close/200", c_gas / 200, c_fee / 200),
                                     ("channel 200 ticks: (open+close)/200", (o_gas + c_gas) / 200, (o_fee + c_fee) / 200)):
                rows.append({"chain": chain, "version": version, "scheme": scheme, "gas_per_tick": gas,
                             "fee_wei_per_tick": wei, "fee_eur_per_tick": wei / 1e18 * eur,
                             "min_tick_value_eur_fee_le_1pct": 100 * wei / 1e18 * eur,
                             "prices": "costs_2026-10-14 median", "eth_eur": eur})
    pd.DataFrame(rows).to_csv(OUT / "v3_economics.csv", index=False, float_format="%.6g")

    # Thesis Table 27 (mainnet cost table) with v3 gas: every operation, median and p10/p90 prices.
    # Deltas: E1 real txs (settle, open, close_only, deploy); settle_first from the Foundry snapshots
    # (+668: contracts/snapshots/PaymentChannel.json vs .v2.json; E1's first settle paid a NEW payout
    # account, a different scenario). L1 data fees kept at v2 values (deploy/open understated: longer
    # bytecode/calldata in v3; settle/close calldata unchanged).
    delta = {**E1_DELTA, "deploy": 2_290_527 - 2_037_870, "settle (first on channel)": 112_121 - 111_453}
    t27 = []
    for chain in ("eth-mainnet", "base-mainnet"):
        for op in ("settle", "settle (first on channel)", "open (later channel)", "close (only settlement)", "deploy"):
            row = {"chain": chain, "operation": op}
            for stat in ("median", "p10", "p90"):
                r = costs[(costs.chain == chain) & (costs.operation == op) & (costs.price_stat == stat)].iloc[0]
                gas3 = r["gas"] + delta[op]
                row.update({"gas_v2": r["gas"], "gas_v3": gas3,
                            f"eur_v2_{stat}": r["cost_eur"],
                            f"eur_v3_{stat}": (gas3 * r["gas_price_wei"] + r["l1_fee_wei"]) / 1e18 * eur})
            t27.append(row)
    pd.DataFrame(t27).to_csv(OUT / "v3_table27.csv", index=False, float_format="%.6g")


if __name__ == "__main__":
    raise SystemExit(main())
