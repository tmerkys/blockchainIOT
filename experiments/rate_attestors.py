"""P3 "attestor agrees" attestors on THIS PC (author, 2026-12-02): toll operator :8111, edge server :8131.

    python experiments/rate_attestors.py up      # before the P3 block (live: Base Sepolia, the v3 contract)
    python experiments/rate_attestors.py down    # after the P3 block: stops them, deletes the key files

Each is a normal `merchant.serve` with MERCHANT_RATE_SWITCH=1 (`POST /rate`: the service on that
channel really runs at factor x nominal, so this attestor's own meter agrees with the device), plain
HTTP on 127.0.0.1 only (the gateway is on the same PC), `MERCHANT_LOCATION=pc_rate_attestor`, and a
THROWAWAY key generated here, kept in a temp env file that `down` deletes. The key is never a payout
or pinned address of the honest set-up: payout is the repo .env's PAYOUT_ADDRESS, and the channels
these attestors consent to are P3 hold-path channels only (deposits stay locked, D4). The honest Pi
instances never have the switch (deploy/setup_v3_1_merchants.sh refuses it).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments import p1_stack as stack  # noqa: E402

DIR = stack.STATE_DIR / "rate_attestors"
RATE_PAIRS = [p for p, v in stack.PAIRS.items() if v.get("pc_local")]


def merchant_env(pair: str, payout: str, chain_id: int, contract: str) -> dict[str, str]:
    from eth_account import Account

    p = stack.PAIRS[pair]
    return {"MERCHANT_PRIVATE_KEY": "0x" + bytes(Account.create().key).hex(), "MERCHANT_PAYOUT_ADDRESS": payout,
            "MERCHANT_CHAIN_ID": str(chain_id), "MERCHANT_VERIFYING_CONTRACT": contract,
            "MERCHANT_SERVICE_PROFILE": p["profile"], "MERCHANT_ALLOWED_IPS": "127.0.0.1",
            "MERCHANT_PORT": str(p["merchant_port"]), "MERCHANT_HOST": "127.0.0.1", "MERCHANT_PLAIN_HTTP": "1",
            "MERCHANT_LOCATION": stack.PC_LOCATION, "MERCHANT_RATE_SWITCH": "1"}


def spawn(pair: str, env_file: Path, log: Path) -> int:
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
    menv = {k: v for k, v in os.environ.items() if not k.startswith("MERCHANT_")}
    menv.update({"MERCHANT_ENV_FILE": str(env_file), "PYTHONUNBUFFERED": "1"})
    return subprocess.Popen([sys.executable, "-m", "merchant.serve"], cwd=REPO_ROOT, env=menv,
                            stdout=open(log, "w", encoding="utf-8"), stderr=subprocess.STDOUT,
                            creationflags=flags).pid


def up() -> None:
    from scripts.e2e_m1 import load_env

    DIR.mkdir(parents=True, exist_ok=True)
    if (DIR / "pids.json").exists():
        raise SystemExit("already up (run `down` first)")
    env = load_env(REPO_ROOT / ".env")
    pids = {}
    for pair in RATE_PAIRS:
        f = DIR / f"{pair}.env"
        lines = merchant_env(pair, env["PAYOUT_ADDRESS"], int(stack.CFG["chain_id"]), stack.CFG["v3_contract"])
        f.write_text("".join(f"{k}={v}\n" for k, v in lines.items()), encoding="utf-8")
        pids[pair] = spawn(pair, f, DIR / f"{pair}.log")
    (DIR / "pids.json").write_text(json.dumps(pids), encoding="utf-8")
    time.sleep(6)
    for pair in RATE_PAIRS:
        h = stack.merchant_health(pair)
        print(f"  {pair:10} :{stack.PAIRS[pair]['merchant_port']} {h['merchant']} {h['profile']} "
              f"rateSwitch={h.get('rateSwitch')} location={h['location']} chain {h['chainId']}")


def down() -> None:
    f = DIR / "pids.json"
    if f.exists():
        for pair, pid in json.loads(f.read_text()).items():
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt" else ["kill", str(pid)],
                           capture_output=True)
            print(f"  stopped {pair}")
        f.unlink()
    for e in DIR.glob("*.env"):
        e.unlink()
    print("  throwaway attestor key files deleted")


if __name__ == "__main__":
    {"up": up, "down": down}[sys.argv[1]]()
