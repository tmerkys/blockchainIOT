"""E4 live, redone cleanly: a FRESH channel per trial (docs/ai_errors.md #23).

    python experiments/e4_live_fresh.py provision --sizes 2,8,30 --positions early,late --reps 3 \
        --deposit-wei 5000000000000 --max-spend-wei 2000000000000000      # live: opens channels
    python experiments/e4_live_fresh.py gateway start|status|stop             # the V3 gateway only (:8013)
    python experiments/e4_live_fresh.py run --seed 104                          # the trials, one at a time

Why: the first live sweep (`e4_live_20261201T151211Z.csv`) ran all 18 trials on one aged
channel. The merchant compares CHANNEL totals, so accepted over-claims accumulated and the
outcome depended on run order. Here every trial (size x position x rep) gets its own new
v3 channel, so each trial starts from the same state as the local sweep: paid = 0, empty
merchant history, the gateway policy seeing the channel for the first time.

The Pi runs the unmodified `experiments/e4_sweep.py --live` (one trial per call:
`--sizes S --positions P --reps 1`) with the V3 overlay (`~/iotpay/.env.e2.V3`: TLS, mTLS
merchant, receipts verified) and `CHANNEL_ADDRESS` overridden for that trial. Hold path
only: the trials themselves send no transaction; the only spend is the channel opens.
Trial order is shuffled with a recorded seed. Output: experiments/results/e4_livefresh_<utc>.csv
(the sweep's columns + trial metadata) and e4_fresh_channels.json (addresses and open txs).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import random
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments import e2_stack  # noqa: E402  (V3 gateway config, channels file, contract)
from experiments.e4_sweep import FIELDS  # noqa: E402
from experiments.runner import ssh, ssh_argv  # noqa: E402

CHANNELS_FILE = REPO_ROOT / "experiments" / "results" / "e4_fresh_channels.json"
PI_REPO = "~/iotpay"
PI_OUT = "/tmp/e4fresh"
STATE = e2_stack.STATE_DIR / "e4fresh-gateway.json"
EXTRA = ["trial_order", "rep_index", "channel", "open_tx", "seed", "wifiPowersave", "cpuGovernor", "commit",
         "piCommit", "gatewayPort", "contract"]


def say(msg: str) -> None:
    print(msg, flush=True)


# --- provision ---------------------------------------------------------------------------------


def provision(sizes: list[str], positions: list[str], reps: int, deposit: int, max_spend: int) -> None:
    from eth_account import Account
    from web3 import Web3
    from web3.logs import DISCARD

    from scripts.e2e_m1 import load_env
    from scripts.m2_setup import consent_deadline, load_artifact, merchant_consent, send
    from shared.envcheck import env_address

    if CHANNELS_FILE.exists():
        raise SystemExit(f"{CHANNELS_FILE.name} exists; refusing to open a second set")
    day = e2_stack.channels()
    env = load_env(REPO_ROOT / ".env")
    env["MERCHANT_URL"] = e2_stack.CFG["merchant_https"]
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    chain_id = int(e2_stack.CFG["chain_id"])
    if w3.eth.chain_id != chain_id:
        raise SystemExit(f"RPC is chain {w3.eth.chain_id}, expected {chain_id}")
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"])
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"])
    payout = env_address(env, "PAYOUT_ADDRESS")
    device = Web3.to_checksum_address(day["device"])
    abi, _ = load_artifact()
    v3 = w3.eth.contract(address=e2_stack.V3_CONTRACT, abi=abi)
    cells = [(s, p, r) for s in sizes for p in positions for r in range(reps)]
    bal0 = w3.eth.get_balance(funder.address)
    out: dict[str, Any] = {"device": device, "gateway": gateway.address, "v3_contract": e2_stack.V3_CONTRACT,
                           "payout": payout, "deposit_wei": deposit, "funder_balance_before": bal0,
                           "opened_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "trials": []}
    spent = 0  # fees + deposits (deposits counted as spent: they stay locked until close())
    for size, pos, rep in cells:
        if out["trials"]:
            per_open = max(t["fee_wei"] for t in out["trials"]) + deposit
            if spent + per_open > max_spend:
                say(f"  budget: next open would exceed {max_spend} wei (spent {spent}); stopping")
                break
        merchant, consent, deadline = merchant_consent(
            env, device=device, gateway=gateway.address, payout=payout, chain_id=chain_id,
            contract=e2_stack.V3_CONTRACT, deadline=consent_deadline(w3, 3600))
        rc = send(w3, funder, v3.functions.open(device, gateway.address, merchant, payout, deadline, bytes(consent)),
                  f"open +{size}% {pos} rep {rep}", value=deposit)
        ev = v3.events.ChannelOpened().process_receipt(rc, errors=DISCARD)[0]["args"]
        l1 = rc.get("l1Fee") or 0
        l1 = int(l1, 0) if isinstance(l1, str) else int(l1)  # OP-stack receipts: hex string or int
        fee = rc["gasUsed"] * rc["effectiveGasPrice"] + l1
        spent += fee + deposit
        out["trials"].append({"size_pct": size, "position": pos, "rep": rep, "channel": ev["channel"],
                              "open_tx": rc["transactionHash"].hex(), "gasUsed": rc["gasUsed"],
                              "effectiveGasPrice": rc["effectiveGasPrice"], "l1Fee": l1, "fee_wei": fee})
        CHANNELS_FILE.write_text(json.dumps(out, indent=2), encoding="utf-8")  # after every open
    out["funder_balance_after"] = w3.eth.get_balance(funder.address)
    out["spent_fees_plus_deposits_wei"] = spent
    out["skipped"] = [f"+{s}% {p} rep {r}" for s, p, r in cells[len(out["trials"]):]]
    CHANNELS_FILE.write_text(json.dumps(out, indent=2), encoding="utf-8")
    say(f"  opened {len(out['trials'])}/{len(cells)}; fees+deposits {spent} wei; "
        f"balance {bal0} -> {out['funder_balance_after']}")


# --- the V3 gateway alone ------------------------------------------------------------------------


def gateway(cmd: str) -> int:
    g = e2_stack.GATEWAYS["V3"]
    if cmd == "start":
        e2_stack.STATE_DIR.mkdir(exist_ok=True)
        log = open(e2_stack.STATE_DIR / "e4fresh-gateway-V3.log", "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / "gateway_serve.py"), "--env-file",
                              str(REPO_ROOT / ".env"), "--port", str(g["port"])], cwd=REPO_ROOT,
                             env=e2_stack.gateway_env("V3", e2_stack.channels()), stdout=log,
                             stderr=subprocess.STDOUT, creationflags=(0x00000008 | 0x00000200) if os.name == "nt" else 0)
        STATE.write_text(json.dumps({"pid": p.pid}), encoding="utf-8")
        say(f"  V3 gateway pid {p.pid} on :{g['port']}, log {log.name}")
        time.sleep(8)
    if cmd == "stop":
        if STATE.exists():
            pid = json.loads(STATE.read_text(encoding="utf-8"))["pid"]
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt" else ["kill", str(pid)])
            STATE.unlink()
        return 0
    from shared.tls import get_json

    try:
        h = get_json(f"https://127.0.0.1:{g['port']}/health", timeout=15)
        say(f"  V3: {h.get('status')} contract {h.get('paymentChannel')} submit {h.get('submit')} "
            f"merchant link {(h.get('merchantLink') or {}).get('tls')}")
        return 0 if h.get("status") == "ok" else 1
    except Exception as exc:  # noqa: BLE001
        say(f"  V3: DOWN ({type(exc).__name__})")
        return 1


# --- run -----------------------------------------------------------------------------------------


def pi_conditions() -> dict[str, str]:
    ps = ssh('nmcli -g 802-11-wireless.powersave connection show '
             '"$(nmcli -g GENERAL.CONNECTION device show wlan0)"').strip()
    gov = "/".join(sorted(set(ssh("cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor").split())))
    return {"wifiPowersave": ps, "cpuGovernor": gov}


def run(seed: int, require_powersave: str, require_governor: str) -> None:
    ch = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
    trials = list(ch["trials"])
    random.Random(seed).shuffle(trials)
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                          text=True).stdout.strip()
    pi_head = ssh(f"cd {PI_REPO} && git rev-parse --short HEAD && git status --short -- experiments/e4_sweep.py "
                  "device shared").split()
    if len(pi_head) != 1:
        raise SystemExit(f"Pi checkout is not clean at the device code: {pi_head}")
    if gateway("status") != 0:
        raise SystemExit("V3 gateway is not up")
    out = REPO_ROOT / "experiments" / "results" / f"e4_livefresh_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    ssh(f"mkdir -p {PI_OUT}")
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS + EXTRA)
        w.writeheader()
        for i, t in enumerate(trials, 1):
            cond = pi_conditions()
            if cond["wifiPowersave"] != require_powersave or cond["cpuGovernor"] != require_governor:
                raise SystemExit(f"Pi conditions changed before trial {i}: {cond}")
            remote = f"{PI_OUT}/t{i:02d}.csv"
            cmd = (f"cd {PI_REPO} && set -a && . ./.env.e2.V3 && set +a && "
                   f"export CHANNEL_ADDRESS={shlex.quote(t['channel'])} && rm -f {remote} && "
                   f"./venv/bin/python experiments/e4_sweep.py --live --sizes {t['size_pct']} "
                   f"--positions {t['position']} --reps 1 --out {remote} >/dev/null 2>&1; cat {remote}")
            say(f"  trial {i}/{len(trials)}: +{t['size_pct']}% {t['position']} rep {t['rep']}  {t['channel']}")
            # Not runner.ssh: its text=True decodes with the Windows code page, which turned the
            # merchant's "±" into "Â±" in the first run's reason column (repaired, ai_errors #29).
            text = subprocess.run(ssh_argv(cmd), capture_output=True, timeout=300).stdout.decode("utf-8")
            rows = list(csv.DictReader(io.StringIO(text)))
            if len(rows) != 1:
                raise SystemExit(f"trial {i}: expected one row, got {len(rows)}: {text[:300]!r}")
            r = rows[0]
            w.writerow({**r, "trial_order": i, "rep_index": t["rep"], "channel": t["channel"],
                        "open_tx": t["open_tx"], "seed": seed, **cond, "commit": head, "piCommit": pi_head[0],
                        "gatewayPort": e2_stack.GATEWAYS["V3"]["port"], "contract": ch["v3_contract"]})
            fh.flush()
            say(f"      -> {r['outcome']} ({r['layer']})  meter {r['meter_units']} claimed {r['claimed_units']}")
    say(f"  wrote {out}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E4 live with a fresh channel per trial.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("provision")
    p.add_argument("--sizes", default="2,8,30")
    p.add_argument("--positions", default="early,late")
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--deposit-wei", type=int, default=5 * 10**12)
    p.add_argument("--max-spend-wei", type=int, required=True)
    g = sub.add_parser("gateway")
    g.add_argument("action", choices=["start", "status", "stop"])
    r = sub.add_parser("run")
    r.add_argument("--seed", type=int, required=True)
    r.add_argument("--require-powersave", default="disable")
    r.add_argument("--require-governor", default="performance")
    a = ap.parse_args(argv)
    if a.cmd == "provision":
        provision(a.sizes.split(","), a.positions.split(","), a.reps, a.deposit_wei, a.max_spend_wei)
    elif a.cmd == "gateway":
        return gateway(a.action)
    else:
        run(a.seed, a.require_powersave, a.require_governor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
