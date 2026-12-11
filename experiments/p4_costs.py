"""v3.1 P4: mainnet cost simulation of the v3 contract at the 2026-10-14 reference blocks (READ-ONLY).

    python experiments/p4_costs.py                 # validation, then v3 + single-sig baseline
    python experiments/p4_costs.py --validate-only

Replaces the Δ-method v3 rows (`experiments/analysis/v3_table27.csv`) with an `eth_simulateV1`
simulation of the v3 bytecode AT the blocks the 2026-10-14 cost table used as its head
(`costs_2026-10-14.json`: Ethereum 26,192,178, Base 52,604,441), priced with that table's own
gas-price window and ETH/EUR. Mainnet is read-only: `eth_simulateV1`, `eth_call`,
`eth_feeHistory`; nothing is signed with a project key, nothing is sent.

**Nodes.** Ethereum: eth.drpc.org (public, no key). On 2026-10-14 the table used
ethereum-rpc.publicnode.com, which no longer serves historical state without a token
(`experiments/results/p4_node_check_20261202T001035Z.json`). Base: mainnet.base.org, as on
2026-10-14.

**Step 1, validation (author, 2026-12-02): before any v3 number, the v2 contract (results-v2
bytecode, `../iotpay-v2` worktree at c19) is re-simulated at the same two blocks with the new
nodes and compared with `costs_2026-10-14.json`. If any value differs, P4 stops.** "Differs" is
judged on execution gas: the 2026-10-14 table, like this script, used random throwaway keys and
serviceRefs, so its calldata contained a random number of zero bytes (4 gas each instead of 16).
That noise is visible in the reference itself: the same `settle` is 77,229 on Ethereum and 77,217
on Base, 12 gas apart. A value therefore counts as equal iff the difference is fully explained by
zero-byte calldata noise: a multiple of 12 (6 for labels that are the mean of two calls) and at
most 4 zero bytes (48 gas) away. `deploy` (no random bytes) must match exactly. Each label is
simulated `--reps` times; every repetition must satisfy the rule.

**Step 2, v3 + baseline.** The v3 lifecycle (costs.lifecycle_calls, the same scenarios as the
2026-10-14 table) and the test-only `SingleSigPayoutChannel` (v3 with device-only settle/close)
at the same blocks, `--reps` repetitions each, mean reported with min-max. Plus the v3 testnet
control: Base Sepolia at `latest` vs the E1 real transactions (`costs.MEASURED_BY_VERSION["v3"]`).

**Step 3, prices.** Gas price (median, p10, p90) and ETH/EUR are taken from
`costs_2026-10-14.json` unchanged (the same window by construction). Base's L1 data fee depends
on each transaction's bytes, so it is re-sampled for every v3 / baseline operation at the SAME 25
Base blocks the 2026-10-14 table sampled (head - i x 1800, i = 24..0); v2 `settle` is re-sampled
there too, as a check against the stored 2026-10-14 figure.

Outputs (new files only; costs_2026-10-14.* and v3_table27.csv are never touched):
  experiments/analysis/v3_1_p4_validation.csv   v2 at the reference blocks vs 2026-10-14
  experiments/analysis/v3_1_p4_gas.csv          gas per operation, v3 and single-sig baseline
  experiments/analysis/v3_1_p4_costs.csv        cost per operation (median / p10 / p90), EUR
  experiments/analysis/v3_1_p4_table27.csv      the mainnet cost-table rows: v2 (2026-10-14) vs v3 (simulated)
  experiments/analysis/v3_1_p4.json             everything else (nodes, blocks, reps, L1 samples)
"""

from __future__ import annotations

import argparse
import json
import secrets
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "experiments"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eth_abi import encode as abi_encode  # noqa: E402
from eth_account import Account  # noqa: E402
from eth_utils import keccak, to_checksum_address  # noqa: E402
from web3 import Web3  # noqa: E402

import costs  # noqa: E402  (lifecycle_calls, rpc, sign, open_call_data, controls)
from shared.voucher import Voucher  # noqa: E402

OUT = REPO_ROOT / "experiments" / "analysis"
REF_JSON = OUT / "costs_2026-10-14.json"
ARTIFACTS = {
    "v2": REPO_ROOT.parent / "iotpay-v2" / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json",
    "v3": REPO_ROOT / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json",
    "single_sig_payout": REPO_ROOT / "contracts" / "out" / "SingleSigPayoutChannel.sol" / "SingleSigPayoutChannel.json",
}
NODES = {"eth-mainnet": ("https://eth.drpc.org", 1), "base-mainnet": ("https://mainnet.base.org", 8453)}
BASE_SEPOLIA = ("https://base-sepolia-rpc.publicnode.com", 84532)
REF_BLOCKS = {"eth-mainnet": 26_192_178, "base-mainnet": 52_604_441}
AVERAGED = {"settle", "open"}  # labels that are the mean of two calls in costs.lifecycle_calls
MAX_ZERO_BYTES = 4


def rpc(url: str, method: str, params: list) -> Any:
    """costs.rpc with backoff: the public nodes rate-limit bursts (drpc: 'Public endpoint rate limit')."""
    import time

    for attempt in range(8):
        try:
            return costs.rpc(url, method, params)
        except Exception as exc:  # noqa: BLE001
            if attempt == 7 or not any(s in str(exc).lower() for s in ("rate limit", "429", "timed out", "timeout",
                                                                         "too many", "connection")):
                raise
            time.sleep(2 * 2**attempt)


def load(variant: str) -> tuple[list, str]:
    art = json.loads(ARTIFACTS[variant].read_text(encoding="utf-8"))
    return art["abi"], art["bytecode"]["object"]


def lifecycle(variant: str, chain_id: int) -> tuple[list[dict], dict]:
    """costs.lifecycle_calls for `variant`'s bytecode. For the single-sig baseline the settle /
    close calls carry the device signature only."""
    abi, bytecode = load(variant)
    saved = costs.load_contract
    costs.load_contract = lambda: (abi, bytecode)  # lifecycle_calls reads the artifact through this
    try:
        if variant != "single_sig_payout":
            calls, overrides, _ = costs.lifecycle_calls(chain_id)
            return calls, overrides
        # same scenarios, device-only signatures (costs.lifecycle_calls signs with all three)
        w3 = Web3()
        gateway = Account.from_key(secrets.token_bytes(32))
        addr = costs.create_address(gateway.address, 0)
        c = w3.eth.contract(address=addr, abi=abi)
        calls: list[dict] = [{"from": gateway.address, "data": bytecode, "label": "deploy"}]
        overrides = {gateway.address: {"balance": hex(10**20)}}

        def channel(index: int, open_label: str, steps: list[str], funded: bool) -> None:
            device, merchant = (Account.from_key(secrets.token_bytes(32)) for _ in range(2))
            payout = Account.from_key(secrets.token_bytes(32)).address
            if funded:
                overrides[payout] = {"balance": hex(10**18)}
            ch = to_checksum_address(keccak(abi_encode(
                ["address"] * 3 + ["uint256"], [device.address, gateway.address, merchant.address, index]))[12:])
            calls.append({"from": gateway.address, "to": addr, "value": hex(costs.DEPOSIT), "label": open_label,
                          "data": costs.open_call_data(c, chain_id, device, gateway, merchant, payout)})
            for n, label in enumerate(steps, 1):
                v = Voucher(channel=ch, nonce=n, cumulativeAmount=n * 39_000_000_000,
                            serviceRef=secrets.token_bytes(32), deadline=2**40)
                args = [(v.channel, v.nonce, v.cumulativeAmount, v.serviceRef, v.deadline),
                        costs.sign(device, v, chain_id, addr)]
                fn = "close" if label.startswith("close") else "settle"
                calls.append({"from": gateway.address, "to": addr, "label": label, "data": c.encode_abi(fn, args=args)})

        channel(0, "open_first", ["settle_first", "settle", "settle", "close_after_settles"], True)
        channel(1, "open", ["close_only"], True)
        channel(2, "open", ["settle_first_newmerchant"], False)
        return calls, overrides
    finally:
        costs.load_contract = saved


def simulate(variant: str, url: str, chain_id: int, block: int | str) -> tuple[dict[str, int], list[dict]]:
    calls, overrides = lifecycle(variant, chain_id)
    tag = hex(block) if isinstance(block, int) else block
    payload = [{"blockStateCalls": [{"stateOverrides": overrides,
                                     "calls": [{k: v for k, v in c.items() if k != "label"} for c in calls]}],
                "validation": False}, tag]
    result = rpc(url, "eth_simulateV1", payload)[0]["calls"]
    gas: dict[str, list[int]] = {}
    for c, r in zip(calls, result):
        if int(r["status"], 16) != 1:
            raise RuntimeError(f"{variant} @ {url} {tag}: {c['label']} reverted: {r.get('error') or r.get('returnData')}")
        gas.setdefault(c["label"], []).append(int(r["gasUsed"], 16))
    return {k: round(statistics.mean(v)) for k, v in gas.items()}, calls


def explained_by_calldata(label: str, diff: int) -> bool:
    if label == "deploy":
        return diff == 0
    step = 6 if label in AVERAGED else 12
    return diff % step == 0 and abs(diff) <= 12 * MAX_ZERO_BYTES


# --- prices ------------------------------------------------------------------------------------


def l1_fee_samples(calls: list[dict], labels: list[str]) -> dict[str, dict[str, Any]]:
    """GasPriceOracle.getL1Fee for a signed tx of each label's calldata, at the 2026-10-14 sample blocks."""
    url, chain_id = NODES["base-mainnet"]
    head, step = REF_BLOCKS["base-mainnet"], int(24 * 3600 / costs.BLOCK_TIME_S["base-mainnet"]) // 24
    key = Account.from_key(secrets.token_bytes(32))
    selector = keccak(text="getL1Fee(bytes)")[:4]
    out: dict[str, dict[str, Any]] = {}
    for label in labels:
        call = next(c for c in calls if c["label"] == label)
        tx = {"data": call["data"], "value": int(call.get("value", "0x0"), 16), "nonce": 1234, "gas": 3_000_000,
              "maxFeePerGas": 10**8, "maxPriorityFeePerGas": 10**6, "chainId": chain_id, "type": 2}
        if "to" in call:
            tx["to"] = call["to"]
        raw = bytes(Account.sign_transaction(tx, key.key).raw_transaction)
        data = "0x" + (selector + abi_encode(["bytes"], [raw])).hex()
        fees = [int(rpc(url, "eth_call", [{"to": costs.GAS_PRICE_ORACLE, "data": data}, hex(head - i * step)]), 16)
                for i in range(24, -1, -1)]
        fees.sort()
        out[label] = {"samples": len(fees), "median": statistics.median(fees), "p10": fees[int(0.1 * len(fees))],
                      "p90": fees[min(len(fees) - 1, int(0.9 * len(fees)))], "tx_bytes": len(raw)}
    return out


def eth_fee_history_check(ref: dict[str, Any]) -> dict[str, Any]:
    """Recompute the Ethereum gas-price window ending at the reference block on the new node and
    compare with the stored one (a check only; the stored window is what prices P4)."""
    url, _ = NODES["eth-mainnet"]
    head = REF_BLOCKS["eth-mainnet"]
    span = int(24 * 3600 / costs.BLOCK_TIME_S["eth-mainnet"])
    prices: list[int] = []
    for start in range(head - span, head, 1024):
        newest = min(start + 1023, head)
        h = rpc(url, "eth_feeHistory", [hex(newest - start + 1), hex(newest), [50]])
        prices += [int(b, 16) + int(r[0], 16) for b, r in zip(h["baseFeePerGas"][:-1], h["reward"])]
    prices.sort()
    q = lambda p: prices[min(len(prices) - 1, int(p * len(prices)))]  # noqa: E731
    got = {"blocks": len(prices), "median": statistics.median(prices), "p10": q(0.10), "p90": q(0.90)}
    stored = ref["gas_price"]["eth-mainnet"]
    return {"recomputed": got, "stored": {k: stored[k] for k in got},
            "equal": all(float(got[k]) == float(stored[k]) for k in got)}


# --- main --------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 P4: v3 mainnet cost simulation at the 2026-10-14 blocks.")
    ap.add_argument("--reps", type=int, default=5, help="simulations per contract and chain (random keys each)")
    ap.add_argument("--validate-only", action="store_true")
    a = ap.parse_args(argv)
    import pandas as pd

    ref = json.loads(REF_JSON.read_text(encoding="utf-8"))
    assert ref["gas_price"]["eth-mainnet"]["head"] == REF_BLOCKS["eth-mainnet"]
    assert ref["gas_price"]["base-mainnet"]["head"] == REF_BLOCKS["base-mainnet"]
    taken = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta: dict[str, Any] = {"taken_utc": taken, "reference": REF_JSON.name, "reference_blocks": REF_BLOCKS,
                            "nodes": {k: v[0] for k, v in NODES.items()},
                            "nodes_2026_10_14": {k: ref["rpc"][k] for k in NODES},
                            "reps": a.reps, "rule": "deploy exact; else diff multiple of 12 (6 for mean-of-two "
                                                    f"labels {sorted(AVERAGED)}) and |diff| <= {12 * MAX_ZERO_BYTES}"}

    print("== 1. validation: v2 (results-v2 bytecode) at the 2026-10-14 blocks, new nodes")
    rows, ok = [], True
    for chain, (url, cid) in NODES.items():
        for rep in range(a.reps):
            gas, _ = simulate("v2", url, cid, REF_BLOCKS[chain])
            for label, g in gas.items():
                r = ref["gas_units"][chain][label]
                good = explained_by_calldata(label, g - r)
                ok &= good
                rows.append({"chain": chain, "node": url, "block": REF_BLOCKS[chain], "rep": rep, "operation": label,
                             "gas_simulated": g, "gas_2026_10_14": r, "diff": g - r,
                             "explained_by_calldata_zero_bytes": good})
    val = pd.DataFrame(rows)
    val.to_csv(OUT / "v3_1_p4_validation.csv", index=False)
    for (chain, label), g in val.groupby(["chain", "operation"], sort=False):
        print(f"  {chain:13} {label:26} ref {g.gas_2026_10_14.iloc[0]:>10,}  sim {sorted(set(g.gas_simulated))}  "
              f"diffs {sorted(set(g['diff']))}  {'ok' if g.explained_by_calldata_zero_bytes.all() else 'DIFFERS'}")
    meta["validation_ok"] = bool(ok)
    print("  wrote experiments/analysis/v3_1_p4_validation.csv")
    if not ok or a.validate_only:
        meta["stopped"] = "validation failed: v3 not simulated" if not ok else "--validate-only"
        (OUT / "v3_1_p4.json").write_text(json.dumps(meta, indent=2, default=float), encoding="utf-8")
        print("  VALIDATION FAILED: STOP P4, v3 not simulated" if not ok else "  validation only, stopping")
        return 3 if not ok else 0

    print("\n== 2. v3 and the single-sig baseline (v3 with device-only settle/close) at the same blocks")
    gas_rows, sims = [], {}
    for variant in ("v3", "single_sig_payout"):
        for chain, (url, cid) in NODES.items():
            per: dict[str, list[int]] = {}
            for rep in range(a.reps):
                gas, calls = simulate(variant, url, cid, REF_BLOCKS[chain])
                sims[(variant, chain)] = calls
                for k, v in gas.items():
                    per.setdefault(k, []).append(v)
            for label, vals in per.items():
                gas_rows.append({"contract": variant, "chain": chain, "block": REF_BLOCKS[chain], "operation": label,
                                 "gas_mean": round(statistics.mean(vals), 1), "gas_min": min(vals), "gas_max": max(vals),
                                 "reps": len(vals)})
                print(f"  {variant:18} {chain:13} {label:26} {statistics.mean(vals):>12,.1f}  [{min(vals):,}-{max(vals):,}]")
    print("  v3 testnet control: Base Sepolia at latest vs E1 real transactions")
    control = {}
    url, cid = BASE_SEPOLIA
    per = {}
    for rep in range(a.reps):
        gas, _ = simulate("v3", url, cid, "latest")
        for k, v in gas.items():
            per.setdefault(k, []).append(v)
    for k, real in costs.MEASURED_BY_VERSION["v3"]["base-sepolia"].items():
        sim = statistics.mean(per[k])
        good = abs(sim - real) <= max(150, 0.002 * real)
        control[k] = {"simulated_mean": sim, "measured_e1": real, "diff": sim - real, "ok": good}
        print(f"    {k:26} sim {sim:>12,.1f}  real {real:>10,}  diff {sim - real:+8.1f}  {'ok' if good else 'MISMATCH'}")
    meta["v3_testnet_control"] = control
    gas_df = pd.DataFrame(gas_rows)
    gas_df.to_csv(OUT / "v3_1_p4_gas.csv", index=False)

    print("\n== 3. prices: 2026-10-14 gas-price window and ETH/EUR; Base L1 fee at the same 25 blocks")
    fee_check = eth_fee_history_check(ref)
    print(f"  Ethereum fee history recomputed on {NODES['eth-mainnet'][0]}: "
          f"{'equal to' if fee_check['equal'] else 'DIFFERS FROM'} the stored window {fee_check}")
    meta["eth_fee_history_check"] = fee_check
    labels = ["deploy", "open", "settle", "settle_first", "close_only", "close_after_settles"]
    l1 = {v: l1_fee_samples(sims[(v, "base-mainnet")], labels) for v in ("v3", "single_sig_payout")}
    v2_calls, _ = lifecycle("v2", NODES["base-mainnet"][1])
    l1["v2_check"] = l1_fee_samples(v2_calls, ["settle"])
    print(f"  v2 settle L1 fee re-sampled: median {l1['v2_check']['settle']['median']:,.0f} wei "
          f"(2026-10-14 stored: {ref['base_l1_fee']['settle']['median']:,.0f})")
    meta["base_l1_fee"] = l1
    eur = ref["eth_eur"]
    ops = {"deploy": {"deploy": 1}, "open (later channel)": {"open": 1},
           "settle (first on channel)": {"settle_first": 1}, "settle": {"settle": 1},
           "close (only settlement)": {"close_only": 1}, "close (after settles)": {"close_after_settles": 1},
           "per tick: settle every tick": {"settle": 1},
           "per tick: channel, close/200": {"close_only": 1 / 200},
           "per tick: channel, (open+close)/200": {"open": 1 / 200, "close_only": 1 / 200}}
    cost_rows = []
    for variant in ("v3", "single_sig_payout"):
        g = gas_df[gas_df.contract == variant]
        for chain in NODES:
            gm = {r.operation: r.gas_mean for r in g[g.chain == chain].itertuples()}
            for op, w in ops.items():
                units = sum(gm[k] * x for k, x in w.items())
                for stat in ("median", "p10", "p90"):
                    l1f = sum(l1[variant][k][stat] * x for k, x in w.items()) if chain == "base-mainnet" else 0.0
                    price = ref["gas_price"][chain][stat]
                    wei = units * price + l1f
                    cost_rows.append({"contract": variant, "chain": chain, "operation": op, "gas": round(units, 1),
                                      "price_stat": stat, "gas_price_wei": price, "l1_fee_wei": l1f, "cost_wei": wei,
                                      "cost_eur": wei / 1e18 * eur})
    cdf = pd.DataFrame(cost_rows)
    cdf.to_csv(OUT / "v3_1_p4_costs.csv", index=False)

    # Mainnet cost-table rows: v2 from the 2026-10-14 table, v3 simulated (replaces the Δ-method v3_table27.csv)
    t27 = []
    old = pd.read_csv(OUT / "costs_2026-10-14.csv")
    names = {"settle": "settle", "settle (first on channel)": "settle (first on channel)",
             "open (later channel)": "open (later channel)", "close (only settlement)": "close (only settlement)",
             "deploy": "deploy"}
    for chain in NODES:
        for op in names:
            o = old[(old.chain == chain) & (old.operation == op)]
            n = cdf[(cdf.contract == "v3") & (cdf.chain == chain) & (cdf.operation == op)]
            row = {"chain": chain, "operation": op, "gas_v2": o.gas.iloc[0], "gas_v3": n.gas.iloc[0]}
            for stat in ("median", "p10", "p90"):
                row[f"eur_v2_{stat}"] = o[o.price_stat == stat].cost_eur.iloc[0]
                row[f"eur_v3_{stat}"] = n[n.price_stat == stat].cost_eur.iloc[0]
            t27.append(row)
    pd.DataFrame(t27).to_csv(OUT / "v3_1_p4_table27.csv", index=False)
    meta["eth_eur"] = eur
    (OUT / "v3_1_p4.json").write_text(json.dumps(meta, indent=2, default=float), encoding="utf-8")
    print("\n  wrote experiments/analysis/v3_1_p4_{validation,gas,costs,table27}.csv and v3_1_p4.json")
    for r in t27:
        print(f"  {r['chain']:13} {r['operation']:26} v2 {r['gas_v2']:>12,.0f}  v3 {r['gas_v3']:>12,.1f}  "
              f"EUR v3 median {r['eur_v3_median']:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
