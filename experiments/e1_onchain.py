"""E1 on-chain check: the v3 (F1 `payout`) contract's gas on real transactions.

    python experiments/e1_onchain.py              # preflight + cost estimate, sends nothing
    python experiments/e1_onchain.py --yes        # send the 7 transactions

Spec E1 asks for "2-3 real transactions on Base Sepolia as a check" of the
Foundry/eth_simulateV1 gas numbers. This sends the smallest lifecycle that covers
every control `experiments/costs.py` keeps for v2, so v3 gets the same controls:

    deploy
    A: open_first, settle_first_newmerchant, settle, close_after_settles
    B: open,       close_only

`settle_first_newmerchant` is what the first payment to a fresh PAYOUT_ADDRESS
is (the receiving account is created by it); the v2 label is kept so the two
versions line up. The scenario matches costs.py: the gateway sends every
transaction AND funds both channels.

As little testnet ETH as possible: deposits are 10 wei, payments 1-3 wei; the cost
is gas only (execution + Base's L1 data fee). The device key is a throwaway made
in memory for this run (E1 measures gas, not the Pi); it is never saved or
printed. v3 F3: the merchant is a throwaway too — E1 measures the contract's gas,
which does not depend on whose keys sign, and the real merchant key must never be
on this PC (a "sign anything" endpoint on the merchant service would defeat its
meter check). The payout is still the real PAYOUT_ADDRESS. No key is printed.

Output: experiments/results/e1_<chain>_<utc>.csv, one row per transaction, written
as each receipt arrives (a failure mid-way keeps the rows already mined).
"""

from __future__ import annotations

import argparse
import csv
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402
from hexbytes import HexBytes  # noqa: E402
from web3 import Web3  # noqa: E402
from web3.logs import DISCARD  # noqa: E402

from gateway.relayer import receipt_int  # noqa: E402
from scripts.e2e_m1 import load_env, require  # noqa: E402
from scripts.m2_setup import consent_deadline, load_artifact, send  # noqa: E402
from shared.rpc import rpc_host  # noqa: E402
from shared.envcheck import env_address  # noqa: E402
from shared.voucher import Voucher, sign_open_terms  # noqa: E402

TESTNETS = {84532: "base-sepolia", 11155111: "eth-sepolia", 31337: "anvil"}
DEPOSIT_WEI = 10
RESULTS = REPO_ROOT / "experiments" / "results"
# Gas the lifecycle should use (Foundry --isolate, contracts/snapshots/PaymentChannel.json),
# plus the deploy; used only for the up-front cost estimate.
SNAPSHOT = REPO_ROOT / "contracts" / "snapshots" / "PaymentChannel.json"
DEPLOY_GAS_ESTIMATE = 2_300_000

FIELDS = [
    "session", "label", "chain", "chainId", "rpcHost", "commit", "dirty", "contract", "channel",
    "txHash", "blockNumber", "status", "gasUsed", "effectiveGasPrice", "l1Fee", "l1GasUsed",
    "l1GasPrice", "calldataBytes", "payout", "utc", "profile", "merchant_location",
]
MERCHANT_LOCATION = "throwaway_key_in_script"  # v3 F3-J column
PROFILE = "n/a"  # contract lifecycle only: no service, no gateway policy (F2-E column kept for uniformity)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True).stdout.strip()


def sign_voucher(account: Any, v: Voucher, chain_id: int, contract: str) -> bytes:
    msg = encode_typed_data(full_message=v.to_typed_data(chain_id=chain_id, verifying_contract=contract))
    return bytes(Account.sign_message(msg, account.key).signature)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E1: v3 gas on real testnet transactions.")
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / ".env")
    parser.add_argument("--yes", action="store_true", help="actually send (default: preflight only)")
    args = parser.parse_args(argv)

    env = load_env(args.env_file)
    rpc_url, gateway_key = require(env, "RPC_URL", "GATEWAY_PRIVATE_KEY")
    payout = env_address(env, "PAYOUT_ADDRESS")  # validated before any use: never echoes the value
    w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
    chain_id = w3.eth.chain_id
    if chain_id not in TESTNETS:
        raise SystemExit(f"chain {chain_id} is not an allowed testnet {sorted(TESTNETS)} (project rule: testnets only)")
    chain = TESTNETS[chain_id]

    gateway = Account.from_key(gateway_key)
    merchant = Account.from_key(secrets.token_bytes(32))  # throwaway (v3 F3), in memory only
    device = Account.from_key(secrets.token_bytes(32))  # throwaway, in memory only
    if payout in {gateway.address, merchant.address, device.address}:
        raise SystemExit("PAYOUT_ADDRESS must be a separate wallet, not a signer")

    abi, bytecode = load_artifact()
    if len(next(i for i in abi if i.get("name") == "open")["inputs"]) == 3:
        raise SystemExit("contracts/out holds the v2 contract; run `forge build` on the v3 sources")

    # --- preflight and cost estimate ---------------------------------------
    import json

    snap = {k: int(v) for k, v in json.loads(SNAPSHOT.read_text(encoding="utf-8")).items()}
    planned = ["open_first", "settle_first_newmerchant", "settle_later", "close_after_settles",
               "open_later", "close_only"]
    gas_total = DEPLOY_GAS_ESTIMATE + sum(snap[k] for k in planned)
    price = w3.eth.gas_price
    exec_cost = gas_total * price
    balance = w3.eth.get_balance(gateway.address)
    payout_balance = w3.eth.get_balance(payout)

    print("=== E1 preflight =================================================")
    print(f"  chain     {chain} ({chain_id}) via {rpc_host(rpc_url)}")
    print(f"  gateway   {gateway.address}  balance {balance:,} wei  (sends + funds)")
    print(f"  merchant  {merchant.address}  (throwaway, this run only; signs only)")
    print(f"  payout    {payout}  balance {payout_balance:,} wei")
    print(f"  device    {device.address}  (throwaway, this run only)")
    print(f"  plan      deploy + {len(planned)} calls, ~{gas_total:,} gas, deposits 2 x {DEPOSIT_WEI} wei")
    print(f"  estimate  {exec_cost:,} wei execution at {price:,} wei/gas (+ L1 data fee on Base)")
    if payout_balance != 0:
        print("  note      payout already holds ETH: the first settle will NOT be a new-account "
              "settle; its row is labelled settle_first instead.")
    if balance < exec_cost * 3 + 2 * DEPOSIT_WEI:
        raise SystemExit("gateway balance below 3x the estimate; top up from a faucet first")
    if not args.yes:
        print("\n  preflight only; rerun with --yes to send")
        return 0

    # --- run ----------------------------------------------------------------
    commit = git("rev-parse", "--short", "HEAD")
    dirty = "1" if git("status", "--porcelain", "--", "contracts/src") else "0"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    session = f"e1_{chain}_{stamp}-{secrets.token_hex(3)}"
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{session}.csv"
    first_label = "settle_first_newmerchant" if payout_balance == 0 else "settle_first"

    with out.open("x", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()

        def record(label: str, receipt: Any, contract_addr: str, channel: str = "") -> None:
            tx = w3.eth.get_transaction(receipt["transactionHash"])
            writer.writerow({
                "session": session, "label": label, "chain": chain, "chainId": chain_id,
                "rpcHost": rpc_host(rpc_url), "commit": commit, "dirty": dirty,
                "contract": contract_addr, "channel": channel,
                "txHash": HexBytes(receipt["transactionHash"]).to_0x_hex(),
                "blockNumber": receipt["blockNumber"], "status": receipt["status"],
                "gasUsed": receipt["gasUsed"], "effectiveGasPrice": receipt.get("effectiveGasPrice"),
                "l1Fee": receipt_int(receipt.get("l1Fee")), "l1GasUsed": receipt_int(receipt.get("l1GasUsed")),
                "l1GasPrice": receipt_int(receipt.get("l1GasPrice")),
                "calldataBytes": len(bytes(tx["input"])), "payout": payout, "profile": PROFILE,
                "merchant_location": MERCHANT_LOCATION,
                "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            fh.flush()

        print("\n=== deploy =======================================================")
        factory = w3.eth.contract(abi=abi, bytecode=bytecode)
        rcpt = send(w3, gateway, factory.constructor(), "deploy")
        addr = rcpt["contractAddress"]
        c = w3.eth.contract(address=addr, abi=abi)
        record("deploy", rcpt, addr)

        def open_(label: str) -> str:
            deadline = consent_deadline(w3, 3600)
            consent = sign_open_terms(merchant, device=device.address, gateway=gateway.address, payout=payout,
                                      deadline=deadline, chain_id=chain_id, verifying_contract=addr)
            r = send(w3, gateway, c.functions.open(device.address, gateway.address, merchant.address, payout,
                                                   deadline, bytes(consent)), label, value=DEPOSIT_WEI)
            ch = c.events.ChannelOpened().process_receipt(r, errors=DISCARD)[0]["args"]["channel"]
            record(label, r, addr, ch)
            return ch

        def pay(label: str, ch: str, nonce: int, amount: int, close: bool) -> None:
            v = Voucher(channel=ch, nonce=nonce, cumulativeAmount=amount, serviceRef=secrets.token_bytes(32),
                        deadline=int(w3.eth.get_block("latest")["timestamp"]) + 3600)
            sigs = [sign_voucher(a, v, chain_id, addr) for a in (device, gateway, merchant)]
            fn = c.functions.close if close else c.functions.settle
            r = send(w3, gateway, fn((v.channel, v.nonce, v.cumulativeAmount, v.serviceRef, v.deadline), *sigs),
                     label)
            record(label, r, addr, ch)

        print("\n=== channel A ====================================================")
        a = open_("open_first")
        pay(first_label, a, 1, 1, close=False)
        pay("settle", a, 2, 2, close=False)
        pay("close_after_settles", a, 3, 3, close=True)

        print("\n=== channel B ====================================================")
        b = open_("open")
        pay("close_only", b, 1, 1, close=True)

    print(f"\n  wrote {out.relative_to(REPO_ROOT)}")
    print(f"  gateway spent {balance - w3.eth.get_balance(gateway.address):,} wei "
          f"(incl. {2 * DEPOSIT_WEI} wei deposits, {2 * DEPOSIT_WEI - 4} of it refunded)")
    print(f"  payout received {w3.eth.get_balance(payout) - payout_balance:,} wei (expected 4)")
    time.sleep(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
