"""Orchestrate the first-request delay injection (experiments/e2_delay.py on the Pi). PC side.

    python experiments/e2_delay_run.py provision --n 28 --cap-wei 300000000000000      # live: opens channels
    python experiments/e2_delay_run.py run --levels 0,100,200,300,500 --per-level 10 --seed 106
    python experiments/e2_delay_run.py aged --channel 0x... --delay-ms 300 --sessions 10
    python experiments/e2_delay_run.py qdisc                                             # show the Pi's qdisc

Independence: the merchant keeps per-channel state in memory only (docs/decisions.md, "Merchant
state is in memory"); after its restart with the Pi reboot at 20:50:57 UTC every channel it has
not seen since is new to it. Each `run` trial uses one such MERCHANT-FRESH channel, once:
channels already used in any e2_delay_*.csv, or after the reboot (the truly-default channel), are
never reused. Sessions on one channel are NOT independent (channel-level totals, #15/#23); that is
what `aged` measures on purpose.

Spend (provision only): before each open the GasPriceOracle's L1-fee upper bound for the signed tx
and the gas price are read; the open is skipped, and provisioning stops, if fees + deposits so far
plus this open would exceed --cap-wei. Hold path everywhere else: no transaction.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments import e2_stack  # noqa: E402
from experiments.runner import ssh, ssh_argv  # noqa: E402

RES = REPO_ROOT / "experiments" / "results"
OPENED = RES / "e2_delay_channels.json"
USED_AFTER_REBOOT = {"0x6AEfff48007D85e08dD0cD307003346b332b4E97"}  # truly-default session, 20:57 UTC
ORACLE = "0x420000000000000000000000000000000000000F"
ORACLE_ABI = [{"name": "getL1FeeUpperBound", "type": "function", "stateMutability": "view",
               "inputs": [{"name": "", "type": "uint256"}], "outputs": [{"name": "", "type": "uint256"}]}]
FIELDS = ["kind", "trial_order", "delay_ms", "session", "channel", "channel_source", "outcomes", "refused_at",
          "reason", "first_rtt_ms", "vouchers", "dt", "meter_units_last", "utc", "seed", "wifiPowersave",
          "cpuGovernor", "commit", "piCommit", "piScriptSha256", "gatewayPort", "contract"]


def say(m: str) -> None:
    print(m, flush=True)


def existing_pool() -> list[tuple[str, str]]:
    day = json.loads((RES / "e2_channels.json").read_text(encoding="utf-8"))["channels"]
    e4 = json.loads((RES / "e4_fresh_channels.json").read_text(encoding="utf-8"))["trials"]
    pool = [(t["channel"], "e4_fresh") for t in e4]
    pool += [(day[k], f"e2_{k}") for k in ("V1", "V2", "V3")]
    pool += [("0x69af732caC97151F7bE06C2DeF0E84F222D420D2", "smoke_v3S1")]
    return pool


def opened_pool() -> list[tuple[str, str]]:
    if not OPENED.exists():
        return []
    return [(o["channel"], "opened_for_delay") for o in json.loads(OPENED.read_text(encoding="utf-8"))["opens"]]


def used_channels() -> set[str]:
    used = set(USED_AFTER_REBOOT)
    for f in RES.glob("e2_delay_*.csv"):
        with f.open(encoding="utf-8") as fh:
            used |= {r["channel"] for r in csv.DictReader(fh)}
    return used


# --- provision -----------------------------------------------------------------------------------


def provision(n: int, deposit: int, cap: int) -> None:
    from eth_account import Account
    from web3 import Web3
    from web3.logs import DISCARD

    from scripts.e2e_m1 import load_env
    from scripts.m2_setup import consent_deadline, load_artifact, merchant_consent, send
    from shared.envcheck import env_address

    env = load_env(REPO_ROOT / ".env")
    env["MERCHANT_URL"] = e2_stack.CFG["merchant_https"]
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    if w3.eth.chain_id != 84532:
        raise SystemExit("not Base Sepolia")
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"])
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"])
    payout = env_address(env, "PAYOUT_ADDRESS")
    device = Web3.to_checksum_address(e2_stack.channels()["device"])
    abi, _ = load_artifact()
    v3 = w3.eth.contract(address=e2_stack.V3_CONTRACT, abi=abi)
    oracle = w3.eth.contract(address=ORACLE, abi=ORACLE_ABI)
    state = json.loads(OPENED.read_text(encoding="utf-8")) if OPENED.exists() else {
        "contract": e2_stack.V3_CONTRACT, "deposit_wei": deposit, "cap_wei": cap,
        "funder_balance_before": w3.eth.get_balance(funder.address), "opens": [], "spent_wei": 0}
    for _ in range(n):
        merchant, consent, deadline = merchant_consent(
            env, device=device, gateway=gateway.address, payout=payout, chain_id=84532,
            contract=e2_stack.V3_CONTRACT, deadline=consent_deadline(w3, 3600))
        call = v3.functions.open(device, gateway.address, merchant, payout, deadline, bytes(consent))
        tx = call.build_transaction({"from": funder.address, "value": deposit, "chainId": 84532,
                                     "nonce": w3.eth.get_transaction_count(funder.address, "pending")})
        raw = funder.sign_transaction(tx).raw_transaction
        projected = tx["gas"] * w3.eth.gas_price + oracle.functions.getL1FeeUpperBound(len(raw)).call() + deposit
        if state["spent_wei"] + projected > cap:
            say(f"  cap: spent {state['spent_wei']} + projected {projected} > {cap}; stopping")
            state["stopped_by_cap"] = True
            break
        rc = send(w3, funder, call, f"open delay channel {len(state['opens']) + 1}", value=deposit)
        l1 = rc.get("l1Fee") or 0
        l1 = int(l1, 0) if isinstance(l1, str) else int(l1)
        fee = rc["gasUsed"] * rc["effectiveGasPrice"] + l1
        ch = v3.events.ChannelOpened().process_receipt(rc, errors=DISCARD)[0]["args"]["channel"]
        state["opens"].append({"channel": ch, "tx": rc["transactionHash"].hex(), "gasUsed": rc["gasUsed"],
                               "l1Fee": l1, "fee_wei": fee, "projected_wei": projected,
                               "utc": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        state["spent_wei"] += fee + deposit
        OPENED.write_text(json.dumps(state, indent=2), encoding="utf-8")
    state["funder_balance_after"] = w3.eth.get_balance(funder.address)
    OPENED.write_text(json.dumps(state, indent=2), encoding="utf-8")
    say(f"  opened {len(state['opens'])} in total; spent (fees + deposits) {state['spent_wei']} wei")


# --- run / aged ----------------------------------------------------------------------------------


def pi_conditions() -> dict[str, str]:
    ps = ssh('nmcli -g 802-11-wireless.powersave connection show '
             '"$(nmcli -g GENERAL.CONNECTION device show wlan0)"').strip()
    gov = "/".join(sorted(set(ssh("cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor").split())))
    return {"wifiPowersave": ps, "cpuGovernor": gov}


def qdisc() -> str:
    return ssh("/usr/sbin/tc qdisc show dev wlan0").strip()


def pi_session(channel: str, delay: int, sessions: int, vouchers: int, dt: float) -> list[dict[str, Any]]:
    cmd = (f"cd ~/iotpay && set -a && . ./.env.e2.V3 && set +a && export CHANNEL_ADDRESS={shlex.quote(channel)} && "
           f"./venv/bin/python experiments/e2_delay.py --delay-ms {delay} --sessions {sessions} "
           f"--vouchers {vouchers} --dt {dt} 2>/tmp/e2_delay.err; echo EXIT=$?; tail -3 /tmp/e2_delay.err")
    out = subprocess.run(ssh_argv(cmd), capture_output=True, timeout=120 + 30 * sessions).stdout.decode("utf-8")
    rows = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
    if len(rows) != sessions:
        raise SystemExit(f"{channel} delay {delay}: expected {sessions} rows; output:\n{out[-800:]}")
    return rows


def meta() -> dict[str, Any]:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                          text=True).stdout.strip()
    return {"commit": head, "piCommit": ssh("cd ~/iotpay && git rev-parse --short HEAD").strip(),
            "piScriptSha256": ssh("sha256sum ~/iotpay/experiments/e2_delay.py | cut -c1-16").strip(),
            "gatewayPort": 8013, "contract": e2_stack.V3_CONTRACT}


def check(cond: dict[str, str]) -> None:
    if cond != {"wifiPowersave": "disable", "cpuGovernor": "performance"}:
        raise SystemExit(f"Pi conditions not controlled: {cond}")
    q = qdisc()
    if "netem" in q:
        raise SystemExit(f"a netem qdisc is still on wlan0: {q}")


def run(levels: list[int], per_level: int, seed: int, vouchers: int, dt: float) -> None:
    used = used_channels()
    pool = [(c, s) for c, s in existing_pool() + opened_pool() if c not in used]
    need = len(levels) * per_level
    if len(pool) < need:
        say(f"  only {len(pool)} merchant-fresh channels for {need} trials; running {len(pool)}")
    rng = random.Random(seed)
    k = min(per_level, len(pool) // len(levels))  # equal trials per level if the pool is short
    trials = [d for d in levels for _ in range(k)]
    rng.shuffle(trials)
    rng.shuffle(pool)
    m = meta()
    out = RES / f"e2_delay_fresh_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        try:
            for i, (delay, (ch, src)) in enumerate(zip(trials, pool), 1):
                cond = pi_conditions()
                check(cond)
                r = pi_session(ch, delay, 1, vouchers, dt)[0]
                w.writerow({**{k: r.get(k) for k in FIELDS if k in r}, "kind": "fresh", "trial_order": i,
                            "channel_source": src, "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "seed": seed, **cond, **m})
                fh.flush()
                say(f"  {i:2d}/{len(trials)}  {delay:4d} ms  {src:<16} {r['outcomes']:<40} first rtt {r['first_rtt_ms']}")
        finally:
            say(f"  qdisc after run: {qdisc()}")
    say(f"  wrote {out}")


def aged(channel: str, delay: int, sessions: int, vouchers: int, dt: float) -> None:
    cond = pi_conditions()
    check(cond)
    m = meta()
    out = RES / f"e2_delay_aged_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    try:
        rows = pi_session(channel, delay, sessions, vouchers, dt)
    finally:
        say(f"  qdisc after run: {qdisc()}")
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({**{k: r.get(k) for k in FIELDS if k in r}, "kind": "aged", "trial_order": r["session"],
                        "channel_source": "aged", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "seed": "", **cond, **m})
            say(f"  session {r['session']:2d}: {r['outcomes']}")
    say(f"  wrote {out}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="First-request delay injection, PC side.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("provision")
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--deposit-wei", type=int, default=3 * 10**11)
    p.add_argument("--cap-wei", type=int, required=True)
    r = sub.add_parser("run")
    r.add_argument("--levels", required=True)
    r.add_argument("--per-level", type=int, default=10)
    r.add_argument("--seed", type=int, required=True)
    g = sub.add_parser("aged")
    g.add_argument("--channel", required=True)
    g.add_argument("--delay-ms", type=int, required=True)
    g.add_argument("--sessions", type=int, default=10)
    for x in (r, g):
        x.add_argument("--vouchers", type=int, default=3)
        x.add_argument("--dt", type=float, default=2.0)
    sub.add_parser("qdisc")
    a = ap.parse_args(argv)
    if a.cmd == "provision":
        provision(a.n, a.deposit_wei, a.cap_wei)
    elif a.cmd == "run":
        run([int(x) for x in a.levels.split(",")], a.per_level, a.seed, a.vouchers, a.dt)
    elif a.cmd == "aged":
        aged(a.channel, a.delay_ms, a.sessions, a.vouchers, a.dt)
    else:
        say(qdisc())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
