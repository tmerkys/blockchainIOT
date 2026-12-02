"""v3.1 G4 pre-flight cost check (rule 11), READ-ONLY: balances, gas price, L1 fee, estimate.

    python experiments/preflight_v3_1.py [--block P1] [--json-out experiments/results/...]

Reads, on Base Sepolia (the repo .env's RPC_URL; never printed): the funder's and the
gateway's balances, the current gas price, and the GasPriceOracle L1 data fee for signed
transactions the size of an `open()`, a `settle()` and a `close()` (getL1Fee on a realistic
signed tx, and getL1FeeUpperBound). Multiplies by the planned transaction counts of each G4
block (docs/experiment-day-v3_1.md) and the measured v3 L2 gas (`experiments/costs.py`
MEASURED_BY_VERSION["v3"], E1 real transactions). Deposits are listed separately: they move
to `payout` (settled) or back to the funder (close refund), they are not fees.

Rule 11: a block may start only if its estimate is <= 50 % of the balance that pays it
(gateway: fees; funder: open fees and deposits). The script exits 2 if any requested block
fails that test. Nothing is signed with a project key and nothing is sent.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from eth_abi import encode as abi_encode  # noqa: E402
from eth_account import Account  # noqa: E402
from eth_utils import keccak  # noqa: E402
from web3 import Web3  # noqa: E402

from experiments.costs import MEASURED_BY_VERSION  # noqa: E402
from scripts.e2e_m1 import load_env  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

ORACLE = "0x420000000000000000000000000000000000000F"
GAS = MEASURED_BY_VERSION["v3"]["base-sepolia"]  # open 178,868 / settle 77,909 / close_only 127,515 ...
CALLDATA = {"open": 4 + 32 * 9 + 96, "settle": 644, "close": 644}  # bytes (settle/close: measured 644 B)

# Planned transactions per block (docs/experiment-day-v3_1.md). Deposits in wei per channel.
P1_RUNS, P2_TICKS, P6_RUNS = 30, 50, 30
PROFILES_P1 = ["ev_charging_scaled", "toll_scaled", "sensor_data_scaled", "agent_compute_scaled"]  # D1: scaled ids


def per_run_units(pid: str, gap_max: float = 4.0, settle_s: float = 1.5) -> float:
    """Most units one P1 run can bill: the profile's limit over one gap plus one settle."""
    p = get_profile(pid)
    if p.first_signer == "seller":
        return 1.0  # one reading per offer
    return p.max_units_per_second * (gap_max + settle_s)


P3_TRIAL_UNITS = 200  # P3 deposit per trial in units (experiments/p3_violations.py DEPOSIT_UNITS): far above any claim
PRICE_DIVISOR = 1  # --price-divisor: what-if for sensor_data / agent_compute at a scaled price


def deposit(pid: str, runs: int, units_per_run: float | None = None) -> int:
    p = get_profile(pid)
    div = PRICE_DIVISOR if pid in ("sensor_data", "agent_compute") else 1
    upr = per_run_units(pid) if units_per_run is None else units_per_run
    return int(1.5 * runs * upr * p.price_wei / p.price_per_units / div) + 1


def plan() -> dict[str, dict[str, Any]]:
    b: dict[str, dict[str, Any]] = {}
    b["P1"] = {"opens": 4, "settles": 4 * P1_RUNS, "closes": 4,  # closes refund the unused deposit
               "deposits": {pid: deposit(pid, P1_RUNS) for pid in PROFILES_P1}}
    b["P2"] = {"opens": 4, "settles": 0, "closes": 4,
               "deposits": {pid: deposit(pid, P2_TICKS) for pid in PROFILES_P1}}
    # P3: fresh channel per trial, hold path only (no settle, no close); tiny deposits.
    # experiments/p3_violations.py CASES: toll 6, agent 5, sensor 4 cases (incl. "attestor agrees"), 3 reps
    p3_trials = {"toll_scaled": 6 * 3, "sensor_data_scaled": 4 * 3, "agent_compute_scaled": 5 * 3}
    b["P3"] = {"opens": sum(p3_trials.values()), "settles": 0, "closes": 0,
               "deposits": {f"{pid} x{n}": n * (P3_TRIAL_UNITS * get_profile(pid).price_wei
                                                  // get_profile(pid).price_per_units) for pid, n in p3_trials.items()},
               "note": "deposits stay locked (no close); hold path only"}
    b["P4"] = {"opens": 0, "settles": 0, "closes": 0, "deposits": {}, "note": "read-only mainnet simulation"}
    b["P5"] = {"opens": 0, "settles": 0, "closes": 0, "deposits": {}, "note": "local, no chain"}
    b["P6"] = {"opens": 1, "settles": P6_RUNS, "closes": 1, "deposits": {"ev_charging_scaled": deposit("ev_charging_scaled", P6_RUNS)}}
    return b


def signed_size(w3: Web3, kind: str) -> bytes:
    """A realistic signed tx of that kind's calldata size, from a throwaway key (never sent)."""
    acct = Account.create()
    data = b"\x01" * CALLDATA[kind]  # non-zero bytes: the conservative case for the L1 fee
    tx = {"to": "0x" + "11" * 20, "data": data, "value": 0, "nonce": 1000, "gas": 300_000,
          "maxFeePerGas": 10**9, "maxPriorityFeePerGas": 10**6, "chainId": w3.eth.chain_id, "type": 2}
    return bytes(acct.sign_transaction(tx).raw_transaction)


def l1_fee(w3: Web3, raw: bytes) -> tuple[int, int]:
    get = keccak(text="getL1Fee(bytes)")[:4] + abi_encode(["bytes"], [raw])
    ub = keccak(text="getL1FeeUpperBound(uint256)")[:4] + abi_encode(["uint256"], [len(raw)])
    fee = int.from_bytes(w3.eth.call({"to": ORACLE, "data": "0x" + get.hex()}), "big")
    upper = int.from_bytes(w3.eth.call({"to": ORACLE, "data": "0x" + ub.hex()}), "big")
    return fee, upper


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--block", action="append", help="check only these blocks (default: all)")
    ap.add_argument("--json-out", type=Path, default=None)
    ap.add_argument("--price-divisor", type=int, default=1,
                    help="what-if: sensor_data / agent_compute deposits at price / N (no such profile yet)")
    a = ap.parse_args(argv)
    global PRICE_DIVISOR
    PRICE_DIVISOR = a.price_divisor

    env = load_env(REPO / ".env")
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    if w3.eth.chain_id != 84532:
        raise SystemExit(f"RPC is chain {w3.eth.chain_id}, expected Base Sepolia 84532")
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"]).address
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"]).address
    bal = {"funder": w3.eth.get_balance(funder), "gateway": w3.eth.get_balance(gateway)}
    gas_price = w3.eth.gas_price
    fees = {k: dict(zip(("getL1Fee", "getL1FeeUpperBound"), l1_fee(w3, signed_size(w3, k)))) for k in CALLDATA}
    unit = {"open": GAS["open"], "settle": GAS["settle"], "close": GAS["close_only"]}
    # per-tx cost, conservative: L2 gas x current gas price x 1.5 + the L1 fee upper bound
    per_tx = {k: int(unit[k] * gas_price * 1.5) + fees[k]["getL1FeeUpperBound"] for k in unit}

    out: dict[str, Any] = {
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "chain": "base-sepolia",
        "addresses": {"funder": funder, "gateway": gateway}, "balance_wei": bal, "gas_price_wei": gas_price,
        "l1_fee_wei": fees, "l2_gas_v3": unit, "per_tx_estimate_wei": per_tx, "blocks": {},
        "price_divisor_sensor_agent": PRICE_DIVISOR, "same_payer": funder == gateway,
    }
    ok = True
    for name, b in plan().items():
        if a.block and name not in a.block:
            continue
        # who pays: opens by the funder (scripts/m2_setup.open_channel), settles/closes by the gateway
        funder_fees = b["opens"] * per_tx["open"]
        gateway_fees = b["settles"] * per_tx["settle"] + b["closes"] * per_tx["close"]
        dep = sum(b["deposits"].values())
        if funder == gateway:  # one account pays fees AND deposits: one combined test (rule 11)
            f_ok = g_ok = funder_fees + gateway_fees + dep <= 0.5 * bal["funder"]
        else:
            f_ok = funder_fees + dep <= 0.5 * bal["funder"]
            g_ok = gateway_fees <= 0.5 * bal["gateway"]
        ok &= f_ok and g_ok
        out["blocks"][name] = {**b, "funder_fees_wei": funder_fees, "gateway_fees_wei": gateway_fees,
                               "deposits_total_wei": dep, "funder_ok": f_ok, "gateway_ok": g_ok}
        print(f"{name}: opens {b['opens']:3d} settles {b['settles']:3d} closes {b['closes']:2d} | "
              f"fees funder {funder_fees / 1e18:.6f} gateway {gateway_fees / 1e18:.6f} ETH | "
              f"deposits {dep / 1e18:.6f} ETH | {'OK' if f_ok and g_ok else 'OVER 50 % OF BALANCE'}")
    if funder == gateway:
        print("NOTE: funder and gateway are the same account; each block is tested on fees + deposits together")
    print(f"balances: funder {bal['funder'] / 1e18:.6f} ETH, gateway {bal['gateway'] / 1e18:.6f} ETH; "
          f"gas price {gas_price} wei; L1 fee settle {fees['settle']['getL1Fee']} "
          f"(upper bound {fees['settle']['getL1FeeUpperBound']}) wei")
    path = a.json_out or REPO / "experiments" / "results" / f"preflight_v3_1_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"written {path.resolve().relative_to(REPO)}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
