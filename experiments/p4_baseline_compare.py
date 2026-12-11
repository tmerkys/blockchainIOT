"""v3.1 P4 follow-up: is "3-of-3 vs single signature" like for like in v2 and in v3? (read-only, local)

    python experiments/p4_baseline_compare.py

Question (author, after P4): the v2 comparison gave +22.7 % settle gas (77,233 vs 62,929,
`experiments/analysis/throughput_onchain.csv`, 2026-10-15) and P4 gives +26.3 % for v3 (77,891 vs
61,651.6, `v3_1_p4_gas.csv`). Adding the same payout cost to both should lower the ratio, not raise it.

What this does, all in a temporary Foundry project (nothing in `contracts/` is touched):
  1. builds five contracts with the repo's compiler settings (solc 0.8.36, optimizer OFF, as every
     build in this repo): v2 `PaymentChannel` and `SingleSigChannel` (sources from the `results-v2`
     tag), v3 `PaymentChannel` and `SingleSigPayoutChannel` (working tree), and a like-for-like v2
     baseline `SingleSigCloseV2` = v2 `PaymentChannel` with ONLY the gateway and merchant signatures
     removed (parameters, call arguments, two `recoverCalldata` lines);
  2. checks the build: each contract's runtime bytecode (CBOR metadata stripped) equals the repo /
     results-v2 build, and the same two-signature removal applied to v3 `PaymentChannel` reproduces
     `SingleSigPayoutChannel` byte for byte (so that pair is like for like by construction);
  3. simulates deploy, open, first settle, 3 later settles for each, 5 repetitions, with the
     `experiments/throughput.py` lifecycle (funded receiver; v2 pays `merchant`, v3 pays `payout`)
     through `eth_simulateV1` at the P4 reference blocks (Ethereum 26,192,178 via eth.drpc.org,
     Base 52,604,441 via mainnet.base.org; read-only, no keys);
  4. replays the same lifecycle as real transactions on a LOCAL anvil (`--steps-tracing`) and counts,
     in the last later settle, cold (2,100) and warm (100) SLOADs and the LOG gas.

Output: `experiments/analysis/v3_1_p4_baseline_compare.json` and `..._gas.csv`.
"""

from __future__ import annotations

import collections
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
for p in (str(REPO), str(REPO / "experiments")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pandas as pd  # noqa: E402

import p4_costs  # noqa: E402
import throughput  # noqa: E402

OUT = REPO / "experiments" / "analysis"
V2_OUT = REPO.parent / "iotpay-v2" / "contracts" / "out"  # results-v2 worktree build (see scripts/verify_onchain.py)

# name: (file in the temp project, contract name, signers, repo build to compare with)
VARIANTS: dict[str, tuple[str, str, str, Path | None]] = {
    "v2_3of3": ("v2/PaymentChannelV2.sol", "PaymentChannelV2", "3of3", V2_OUT / "PaymentChannel.sol" / "PaymentChannel.json"),
    "v2_1of1_SingleSigChannel": ("v2/SingleSigChannel.sol", "SingleSigChannel", "1of1",
                                 V2_OUT / "SingleSigChannel.sol" / "SingleSigChannel.json"),
    "v2_1of1_like_for_like": ("v2/SingleSigCloseV2.sol", "SingleSigCloseV2", "1of1", None),
    "v3_3of3": ("v3/PaymentChannel.sol", "PaymentChannel", "3of3",
                REPO / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json"),
    "v3_1of1_SingleSigPayoutChannel": ("v3/SingleSigPayoutChannel.sol", "SingleSigPayoutChannel", "1of1",
                                       REPO / "contracts" / "out" / "SingleSigPayoutChannel.sol" / "SingleSigPayoutChannel.json"),
}


def git_show(ref_path: str) -> str:
    return subprocess.run(["git", "show", ref_path], cwd=REPO, capture_output=True, text=True, check=True,
                          encoding="utf-8").stdout


def strip_two_signatures(src: str, old: str, new: str) -> str:
    """The 3-of-3 contract with only the gateway and merchant signatures removed."""
    s = src.replace(f"contract {old} ", f"contract {new} ", 1)
    params = "bytes calldata sigDevice,\n        bytes calldata sigGateway,\n        bytes calldata sigMerchant"
    call = "_applyVoucher(ch, v, sigDevice, sigGateway, sigMerchant)"
    counts = (s.count(params), s.count(call))
    s = s.replace(params, "bytes calldata sigDevice").replace(call, "_applyVoucher(ch, v, sigDevice)")
    s, k = re.subn(r'\n\s*require\(digest\.recoverCalldata\(sig(Gateway|Merchant)\) == ch\.(gateway|merchant), '
                   r'"bad (gateway|merchant) sig"\);', "", s)
    if counts != (3, 2) or k != 2:
        raise SystemExit(f"{new}: unexpected source shape {counts}, {k} recover lines")
    return s


def runtime(artifact: Path) -> bytes:
    raw = bytes.fromhex(json.loads(artifact.read_text(encoding="utf-8"))["deployedBytecode"]["object"].removeprefix("0x"))
    return raw[: -(int.from_bytes(raw[-2:], "big") + 2)]  # drop the CBOR metadata


def build(tmp: Path) -> dict[str, Any]:
    (tmp / "src" / "v2").mkdir(parents=True)
    (tmp / "src" / "v3").mkdir(parents=True)
    shutil.copytree(REPO / "contracts" / "lib", tmp / "lib")
    if (REPO / "contracts" / "remappings.txt").exists():  # else forge derives them from lib/, as in contracts/
        shutil.copy(REPO / "contracts" / "remappings.txt", tmp / "remappings.txt")
    (tmp / "foundry.toml").write_text('[profile.default]\nsrc = "src"\nout = "out"\nlibs = ["lib"]\n', encoding="utf-8")
    fix = lambda s: s.replace('"../../src/VoucherLib.sol"', '"./VoucherLib.sol"')  # noqa: E731
    v2pc = git_show("results-v2:contracts/src/PaymentChannel.sol").replace("contract PaymentChannel ", "contract PaymentChannelV2 ", 1)
    files = {
        "v2/VoucherLib.sol": git_show("results-v2:contracts/src/VoucherLib.sol"),
        "v2/PaymentChannelV2.sol": v2pc,
        "v2/SingleSigChannel.sol": fix(git_show("results-v2:contracts/test/baseline/SingleSigChannel.sol")),
        "v2/SingleSigCloseV2.sol": strip_two_signatures(v2pc, "PaymentChannelV2", "SingleSigCloseV2"),
        "v3/VoucherLib.sol": (REPO / "contracts" / "src" / "VoucherLib.sol").read_text(encoding="utf-8"),
        "v3/PaymentChannel.sol": (REPO / "contracts" / "src" / "PaymentChannel.sol").read_text(encoding="utf-8"),
        "v3/SingleSigPayoutChannel.sol": fix((REPO / "contracts" / "test" / "baseline" / "SingleSigPayoutChannel.sol")
                                             .read_text(encoding="utf-8")),
    }
    files["v3/SingleSigFromV3.sol"] = strip_two_signatures(files["v3/PaymentChannel.sol"], "PaymentChannel", "SingleSigFromV3")
    for name, text in files.items():
        (tmp / "src" / name).write_text(text, encoding="utf-8")
    subprocess.run(["forge", "build", "--quiet"], cwd=tmp, check=True)
    art = lambda f, c: tmp / "out" / Path(f).name / f"{c}.json"  # noqa: E731
    checks = {}
    for key, (f, c, _, ref) in VARIANTS.items():
        if ref is not None and ref.exists():
            checks[f"{key} == repo build"] = runtime(art(f, c)) == runtime(ref)
    checks["v3 PaymentChannel minus two signatures == SingleSigPayoutChannel"] = (
        runtime(art("v3/SingleSigFromV3.sol", "SingleSigFromV3")) == runtime(art("v3/SingleSigPayoutChannel.sol", "SingleSigPayoutChannel")))
    if not all(checks.values()):
        raise SystemExit(f"build check failed: {checks}")
    layout = {}
    for key in ("v2_3of3", "v3_3of3"):
        f, c, _, _ = VARIANTS[key]
        sl = json.loads(subprocess.run(["forge", "inspect", f"src/{f}:{c}", "storageLayout", "--json"], cwd=tmp,
                                       capture_output=True, text=True, check=True).stdout)
        members = next(v["members"] for t, v in sl["types"].items() if "Channel" in t and v.get("members"))
        layout[key] = [{"field": m["label"], "slot": int(m["slot"]), "offset": m["offset"]} for m in members]
    return {"artifacts": {k: art(f, c) for k, (f, c, _, _) in VARIANTS.items()}, "checks": checks, "layout": layout}


def simulate(arts: dict[str, Path], reps: int = 5) -> pd.DataFrame:
    rows = []
    for chain, (url, cid) in p4_costs.NODES.items():
        for key, (_, _, sig, _) in VARIANTS.items():
            throughput.ARTIFACTS[sig] = arts[key]
            for rep in range(reps):
                calls, overrides, _ = throughput.lifecycle(sig, cid)
                payload = [{"blockStateCalls": [{"stateOverrides": overrides,
                                                 "calls": [{k: v for k, v in c.items() if k != "label"} for c in calls]}],
                            "validation": False}, hex(p4_costs.REF_BLOCKS[chain])]
                res = p4_costs.rpc(url, "eth_simulateV1", payload)[0]["calls"]
                for c, r in zip(calls, res):
                    if int(r["status"], 16) != 1:
                        raise SystemExit(f"{chain} {key} {c['label']} reverted")
                    if c["label"].startswith("settle"):
                        rows.append({"chain": chain, "variant": key, "rep": rep, "label": c["label"],
                                     "gasUsed": int(r["gasUsed"], 16), "calldata_bytes": (len(c["data"]) - 2) // 2})
        print(f"  simulated {chain} at block {p4_costs.REF_BLOCKS[chain]:,}", flush=True)
    return pd.DataFrame(rows)


def trace(arts: dict[str, Path]) -> dict[str, Any]:
    from web3 import Web3

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(["anvil", "--port", str(port), "--silent", "--steps-tracing"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        w3 = Web3(Web3.HTTPProvider(f"http://127.0.0.1:{port}"))
        for _ in range(100):
            if w3.is_connected():
                break
            time.sleep(0.1)
        out = {}
        for key, (_, _, sig, _) in VARIANTS.items():
            throughput.ARTIFACTS[sig] = arts[key]
            calls, overrides, gw = throughput.lifecycle(sig, w3.eth.chain_id)
            for a, o in overrides.items():
                w3.provider.make_request("anvil_setBalance", [a, o["balance"]])
            w3.provider.make_request("anvil_impersonateAccount", [gw.address])
            last = None
            for c in calls:
                tx = {"from": c["from"], "data": c["data"], "gas": 5_000_000}
                if "to" in c:
                    tx["to"] = c["to"]
                if "value" in c:
                    tx["value"] = int(c["value"], 16)
                h = w3.eth.send_transaction(tx)
                r = w3.eth.wait_for_transaction_receipt(h)
                if r.status != 1:
                    raise SystemExit(f"anvil {key} {c['label']} reverted")
                if c["label"] == "settle":
                    last = (h.to_0x_hex() if hasattr(h, "to_0x_hex") else "0x" + h.hex().removeprefix("0x"), r.gasUsed)
            logs = w3.provider.make_request("debug_traceTransaction", [last[0], {"disableStack": True, "disableMemory": True}])["result"]["structLogs"]
            cnt: collections.Counter = collections.Counter()
            log_gas = 0
            for s in logs:
                if s["op"] == "SLOAD":
                    cnt["sload_cold" if s["gasCost"] >= 2100 else "sload_warm"] += 1
                elif s["op"].startswith("LOG"):
                    log_gas += s["gasCost"]
            out[key] = {"gasUsed_local": last[1], "sload_cold": cnt["sload_cold"], "sload_warm": cnt["sload_warm"],
                        "log_gas": log_gas}
        return out
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="iotpay-p4cmp-") as d:
        print("== 1-2. build and check (temporary project, optimizer off as in the repo)")
        b = build(Path(d))
        for k, v in b["checks"].items():
            print(f"  {'OK ' if v else 'BAD'} {k}")
        print("== 3. eth_simulateV1 at the P4 reference blocks (read-only)")
        df = simulate(b["artifacts"])
        print("== 4. local anvil trace of one later settle")
        tr = trace(b["artifacts"])
    later = df[df.label == "settle"].groupby(["chain", "variant"]).gasUsed.agg(["mean", "min", "max", "count"]).reset_index()
    later.to_csv(OUT / "v3_1_p4_baseline_compare_gas.csv", index=False)
    m = {(r.chain, r.variant): r["mean"] for _, r in later.iterrows()}
    pairs = {}
    for chain in p4_costs.NODES:
        for label, a, b_ in (("v2, as in throughput_onchain.csv (baseline without close/_applyVoucher)", "v2_3of3", "v2_1of1_SingleSigChannel"),
                             ("v2, like for like (baseline = v2 PaymentChannel minus two signatures)", "v2_3of3", "v2_1of1_like_for_like"),
                             ("v3, like for like (P4)", "v3_3of3", "v3_1of1_SingleSigPayoutChannel")):
            x, y = m[(chain, a)], m[(chain, b_)]
            pairs[f"{chain}: {label}"] = {"three_of_three": x, "single_sig": y, "diff_gas": x - y, "diff_pct": 100 * (x - y) / y}
    result = {"block": p4_costs.REF_BLOCKS, "nodes": {k: v[0] for k, v in p4_costs.NODES.items()},
              "compiler": "solc 0.8.36, optimizer off (repo foundry.toml default)", "build_checks": b["checks"],
              "channel_storage_layout": b["layout"], "later_settle_gas": pairs, "local_trace_later_settle": tr}
    (OUT / "v3_1_p4_baseline_compare.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    for k, v in pairs.items():
        print(f"  {k}: {v['three_of_three']:,.1f} vs {v['single_sig']:,.1f} = +{v['diff_gas']:,.1f} (+{v['diff_pct']:.1f} %)")
    for k, v in tr.items():
        print(f"  trace {k}: gas {v['gasUsed_local']:,}  SLOAD cold {v['sload_cold']} warm {v['sload_warm']}  LOG {v['log_gas']}")
    print("wrote experiments/analysis/v3_1_p4_baseline_compare.json, v3_1_p4_baseline_compare_gas.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
