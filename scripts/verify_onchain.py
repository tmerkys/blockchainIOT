"""Funder-side check that the gateway did not lie (v3 F5, optional part).

    python scripts/verify_onchain.py --csv experiments/results/<file>.csv --rpc-var BASE_SEPOLIA_DEDICATED_RPC_URL
    python scripts/verify_onchain.py --tx 0x... --channel 0x... --nonce 12 --amount 123 --rpc-var ...

The gateway's signed receipt (F5) proves the answer came from the gateway, not that
the gateway told the truth: it holds the key. This asks the chain directly, through
a DIFFERENT RPC node than the gateway's (`--rpc-var` names an env variable; the
script refuses one whose host equals the rows' `rpcHost`), for every settled row:

  1. the transaction mined with status 1, to the expected contract;
  2. its `Settled` event names the claimed channel, nonce and cumulativeAmount;
  3. the channel's on-chain `paid` has reached that cumulativeAmount.

Read-only (no transactions, no keys). Only the RPC host is ever printed.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from web3 import Web3  # noqa: E402
from web3.logs import DISCARD  # noqa: E402

from scripts.e2e_m1 import load_env  # noqa: E402
from scripts.m2_setup import load_artifact  # noqa: E402
from shared.rpc import rpc_host  # noqa: E402

# The legacy v2 contract (E2 V0) and its results-v2 build artifact (worktree ../iotpay-v2).
LEGACY_V2_CONTRACT = "0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9"
LEGACY_V2_ARTIFACT = REPO_ROOT.parent / "iotpay-v2" / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json"


def check(w3: Web3, contract: Any, *, tx: str, channel: str, nonce: int, amount: int) -> list[str]:
    problems: list[str] = []
    rc = w3.eth.get_transaction_receipt(tx)
    if rc["status"] != 1:
        problems.append("tx reverted")
    if (rc.get("to") or "").lower() != contract.address.lower():
        problems.append(f"tx went to {rc.get('to')}, not {contract.address}")
    events = contract.events.Settled().process_receipt(rc, errors=DISCARD)
    match = [e["args"] for e in events if e["args"]["channel"].lower() == channel.lower()]
    if not match:
        problems.append("no Settled event for this channel")
    elif int(match[0]["nonce"]) != nonce or int(match[0]["cumulativeAmount"]) != amount:
        problems.append(f"Settled says nonce {match[0]['nonce']} / {match[0]['cumulativeAmount']}, "
                        f"gateway claimed {nonce} / {amount}")
    paid = int(contract.functions.channels(Web3.to_checksum_address(channel)).call()[5])
    if paid < amount:
        problems.append(f"channel paid {paid} < claimed {amount}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Independent on-chain check of gateway claims (v3 F5).")
    ap.add_argument("--rpc-var", required=True, help="env variable holding an RPC URL the gateway does NOT use")
    ap.add_argument("--env-file", type=Path, default=REPO_ROOT / ".env")
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--tx")
    ap.add_argument("--channel")
    ap.add_argument("--nonce", type=int)
    ap.add_argument("--amount", type=int)
    ap.add_argument("--contract", help="defaults to the CSV's contract column / PAYMENT_CHANNEL_ADDRESS")
    ap.add_argument("--legacy-contract", default=LEGACY_V2_CONTRACT,
                    help="rows on this contract (E2 V0) are checked with the results-v2 ABI")
    ap.add_argument("--legacy-artifact", type=Path, default=LEGACY_V2_ARTIFACT,
                    help="forge artifact of the results-v2 build (its channels() has 8 fields, not 9)")
    args = ap.parse_args(argv)

    env = load_env(args.env_file)
    url = env.get(args.rpc_var)
    if not url:
        raise SystemExit(f"{args.rpc_var} is not set")
    w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 30}))
    abi, _ = load_artifact()

    if args.csv:
        rows = [r for r in csv.DictReader(args.csv.open(encoding="utf-8")) if r.get("status") == "ok" and r.get("txHash")]
        hosts = {r.get("rpcHost") for r in rows if r.get("rpcHost")}
        if rpc_host(url) in hosts:
            raise SystemExit(f"{rpc_host(url)} is the gateway's own RPC host; use an independent node")
        claims = [(r["txHash"], r["channel"], int(r["nonce"]), int(r["cumulativeAmount"]),
                   args.contract or r["contract"]) for r in rows]
    else:
        if not all([args.tx, args.channel, args.nonce is not None, args.amount is not None]):
            raise SystemExit("--tx needs --channel, --nonce and --amount")
        claims = [(args.tx, args.channel, args.nonce, args.amount,
                   args.contract or env["PAYMENT_CHANNEL_ADDRESS"])]

    print(f"independent RPC host {rpc_host(url)}; {len(claims)} claim(s)")
    bad = 0
    legacy_abi = None
    for tx, channel, nonce, amount, addr in claims:
        use = abi
        if addr.lower() == args.legacy_contract.lower():
            # E2 V0 runs the legacy v2 contract; reading its channels() with the v3 ABI fails
            # to decode (8 return fields vs 9). `paid` is index 5 in both.
            if legacy_abi is None:
                legacy_abi = json.loads(args.legacy_artifact.read_text(encoding="utf-8"))["abi"]
            use = legacy_abi
        c = w3.eth.contract(address=Web3.to_checksum_address(addr), abi=use)
        problems = check(w3, c, tx=tx, channel=channel, nonce=nonce, amount=amount)
        bad += bool(problems)
        print(f"  {tx[:12]}… nonce {nonce}: {'OK' if not problems else 'MISMATCH: ' + '; '.join(problems)}")
    print(f"{len(claims) - bad}/{len(claims)} confirmed on chain")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
