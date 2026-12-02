"""v3.1 G4 dry run on anvil: the whole plan with small n, no testnet ETH.

    python experiments/g4_dryrun.py up       # anvil (block time 2 s) + v3 contract + 5 local merchant roles
    $env:G4_CONFIG = "<printed path>"          # then the normal tooling, e.g. p1_stack.py start ...
    python experiments/g4_dryrun.py down

Differences from the live set-up, and why they are acceptable for a dry run:
  * chain: anvil on this PC (chainId 31337, `--block-time 2`), a fresh v3 deployment; the funder and
    gateway keys of the repo .env are funded with anvil_setBalance (worthless anvil ETH);
  * merchant roles: five local `merchant.serve` processes on this PC, plain HTTP on 127.0.0.1, each
    with a THROWAWAY key generated here and kept in memory / a temp env file (deleted by `down`),
    `merchant_location = pc_dry_run`; sensorfault with MERCHANT_SENSOR_FAULT=1 as on the Pi;
  * the device side is the REAL Pi (keystore, overlays, SSH), so the device scripts are exercised.
Dry-run CSVs go to the temp state directory, never to experiments/results.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments import p1_stack as stack  # noqa: E402

DRY = stack.STATE_DIR / "dry"
ANVIL_PORT = 8545


def up() -> None:
    from eth_account import Account
    from web3 import Web3

    from scripts.e2e_m1 import load_env

    DRY.mkdir(parents=True, exist_ok=True)
    env = load_env(REPO_ROOT / ".env")
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
    pids = {}
    anvil = subprocess.Popen(["anvil", "--host", "127.0.0.1", "--port", str(ANVIL_PORT), "--chain-id", "31337",
                              "--block-time", "2", "--silent"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=flags)
    pids["anvil"] = anvil.pid
    url = f"http://127.0.0.1:{ANVIL_PORT}"
    w3 = Web3(Web3.HTTPProvider(url))
    for _ in range(100):
        try:
            if w3.is_connected():
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"])
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"])
    for a in {funder.address, gateway.address}:
        w3.provider.make_request("anvil_setBalance", [a, hex(10**20)])
    art = json.loads((REPO_ROOT / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json").read_text())
    tx = w3.eth.contract(abi=art["abi"], bytecode=art["bytecode"]["object"]).constructor().build_transaction(
        {"from": funder.address, "nonce": w3.eth.get_transaction_count(funder.address), "chainId": 31337})
    rc = w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(funder.sign_transaction(tx).raw_transaction))
    contract = rc["contractAddress"]
    print(f"  anvil {url}, v3 contract {contract}")
    for pair, p in stack.PAIRS.items():
        key = Account.create()
        lines = {"MERCHANT_PRIVATE_KEY": "0x" + bytes(key.key).hex(), "MERCHANT_PAYOUT_ADDRESS": env["PAYOUT_ADDRESS"],
                 "MERCHANT_CHAIN_ID": "31337", "MERCHANT_VERIFYING_CONTRACT": contract,
                 "MERCHANT_SERVICE_PROFILE": p["profile"], "MERCHANT_ALLOWED_IPS": "127.0.0.1",
                 "MERCHANT_PORT": str(p["merchant_port"]), "MERCHANT_HOST": "127.0.0.1", "MERCHANT_PLAIN_HTTP": "1",
                 "MERCHANT_LOCATION": "pc_dry_run"}
        if pair == "sensorfault":
            lines["MERCHANT_SENSOR_FAULT"] = "1"
        if p.get("pc_local"):  # P3 "attestor agrees" pairs: as experiments/rate_attestors.py
            lines.update({"MERCHANT_RATE_SWITCH": "1", "MERCHANT_LOCATION": stack.PC_LOCATION})
        f = DRY / f"merchant-{pair}.env"
        f.write_text("".join(f"{k}={v}\n" for k, v in lines.items()), encoding="utf-8")
        log = open(DRY / f"merchant-{pair}.log", "w", encoding="utf-8")
        menv = {k: v for k, v in os.environ.items() if not k.startswith("MERCHANT_")}
        menv.update({"MERCHANT_ENV_FILE": str(f), "PYTHONUNBUFFERED": "1"})
        m = subprocess.Popen([sys.executable, "-m", "merchant.serve"], cwd=REPO_ROOT, env=menv, stdout=log,
                             stderr=subprocess.STDOUT, creationflags=flags)
        pids[f"merchant-{pair}"] = m.pid
        print(f"  merchant {pair:12} :{p['merchant_port']} {key.address}")
    cfg = {"mode": "dry", "rpc_url": url, "chain_id": 31337, "v3_contract": contract, "merchant_host": "127.0.0.1",
           "merchant_plain_http": True, "merchant_location": "pc_dry_run",
           "channels_file": str(DRY / "v3_1_channels_dry.json"), "overlay_prefix": ".env.g4dry",
           "results_dir": str(DRY / "results")}
    (DRY / "g4_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    (DRY / "pids.json").write_text(json.dumps(pids), encoding="utf-8")
    time.sleep(6)
    print(f"G4_CONFIG={DRY / 'g4_config.json'}")


def restart_merchants() -> None:
    """Restart the local merchant roles with the same throwaway env files (new code, same addresses)."""
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
    pids = json.loads((DRY / "pids.json").read_text())
    for pair in stack.PAIRS:
        old = pids.get(f"merchant-{pair}")
        if old:
            subprocess.run(["taskkill", "/PID", str(old), "/T", "/F"] if os.name == "nt" else ["kill", str(old)],
                           capture_output=True)
        menv = {k: v for k, v in os.environ.items() if not k.startswith("MERCHANT_")}
        menv.update({"MERCHANT_ENV_FILE": str(DRY / f"merchant-{pair}.env"), "PYTHONUNBUFFERED": "1"})
        log = open(DRY / f"merchant-{pair}.log", "a", encoding="utf-8")
        m = subprocess.Popen([sys.executable, "-m", "merchant.serve"], cwd=REPO_ROOT, env=menv, stdout=log,
                             stderr=subprocess.STDOUT, creationflags=flags)
        pids[f"merchant-{pair}"] = m.pid
        print(f"  merchant {pair} restarted, pid {m.pid}")
    (DRY / "pids.json").write_text(json.dumps(pids), encoding="utf-8")
    time.sleep(6)


def down() -> None:
    f = DRY / "pids.json"
    if f.exists():
        for name, pid in json.loads(f.read_text()).items():
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt" else ["kill", str(pid)],
                           capture_output=True)
            print(f"  stopped {name}")
    for e in DRY.glob("merchant-*.env"):
        e.unlink()  # the throwaway keys
    print("  throwaway merchant env files deleted")


if __name__ == "__main__":
    {"up": up, "down": down, "restart-merchants": restart_merchants}[sys.argv[1]]()
    if len(sys.argv) > 2 and sys.argv[2] == "--wipe":
        shutil.rmtree(DRY, ignore_errors=True)
