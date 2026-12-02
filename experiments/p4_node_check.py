"""P4 prerequisite (v3.1 G4), READ-ONLY: which public mainnet endpoints still serve STATE at the
2026-10-14 reference blocks of the cost table (`experiments/analysis/costs_2026-10-14.json`)?

    python experiments/p4_node_check.py      # writes experiments/results/p4_node_check_<utc>.json

Per endpoint: a state read at the reference block, `eth_simulateV1` at it, and a check that the
answer is real historical state (a value that differs from today's), plus the block's timestamp.
Only host names are recorded (no endpoint here carries a key). No transaction, no key.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

REPO = Path(__file__).resolve().parent.parent
REF = json.loads((REPO / "experiments" / "analysis" / "costs_2026-10-14.json").read_text(encoding="utf-8"))
ETH_BLOCK = int(REF["gas_price"]["eth-mainnet"]["head"])
BASE_BLOCK = int(REF["gas_price"]["base-mainnet"]["head"])
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
GPO = "0x420000000000000000000000000000000000000F"
ENDPOINTS = [
    ("eth", "https://ethereum-rpc.publicnode.com"), ("eth", "https://eth.drpc.org"),
    ("base", "https://mainnet.base.org"), ("base", "https://base-rpc.publicnode.com"), ("base", "https://base.drpc.org"),
]


def rpc(url, method, params):
    r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)
    j = r.json()
    if "error" in j:
        raise RuntimeError(str(j["error"].get("message", j["error"]))[:120])
    return j["result"]


def simulate(url, block):
    r = rpc(url, "eth_simulateV1", [{"blockStateCalls": [{"calls": [
        {"from": "0x00000000000000000000000000000000000000Aa", "to": "0x00000000000000000000000000000000000000Bb",
         "data": "0x"}]}], "validation": False}, hex(block)])
    return int(r[0]["number"], 16)


def check(chain, url):
    block = ETH_BLOCK if chain == "eth" else BASE_BLOCK
    out = {"chain": chain, "host": urlparse(url).hostname, "ref_block": block}
    try:
        b = rpc(url, "eth_getBlockByNumber", [hex(block), False])
        out["ref_block_utc"] = datetime.fromtimestamp(int(b["timestamp"], 16), timezone.utc).isoformat()
        if chain == "eth":
            then = int(rpc(url, "eth_getBalance", [WETH, hex(block)]), 16)
            now = int(rpc(url, "eth_getBalance", [WETH, "latest"]), 16)
            out["probe"] = {"what": "WETH contract ETH balance (wei)", "at_ref": then, "latest": now}
        else:
            then = int(rpc(url, "eth_call", [{"to": GPO, "data": "0x519b4bd3"}, hex(block)]), 16)
            now = int(rpc(url, "eth_call", [{"to": GPO, "data": "0x519b4bd3"}, "latest"]), 16)
            out["probe"] = {"what": "GasPriceOracle.l1BaseFee (wei)", "at_ref": then, "latest": now}
        out["state_at_ref"] = "ok" if then != now else "suspicious (equals latest)"
    except Exception as exc:  # noqa: BLE001
        out["state_at_ref"] = f"refused: {exc}"
    try:
        out["simulateV1_at_ref"] = f"ok (simulated block {simulate(url, block)})"
    except Exception as exc:  # noqa: BLE001
        out["simulateV1_at_ref"] = f"refused: {exc}"
    return out


def main() -> int:
    rows = [check(c, u) for c, u in ENDPOINTS]
    for r in rows:
        print(f"{r['chain']:4s} {r['host']:30s} state: {r['state_at_ref'][:60]:60s} simulate: {r['simulateV1_at_ref'][:50]}")
    stamp = datetime.now(timezone.utc)
    path = REPO / "experiments" / "results" / f"p4_node_check_{stamp:%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps({"utc": stamp.isoformat(timespec="seconds"), "reference": {
        "eth_block": ETH_BLOCK, "base_block": BASE_BLOCK, "prices_taken_utc": REF["prices_taken_utc"]},
        "endpoints": rows}, indent=2), encoding="utf-8")
    print(f"written {path.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
