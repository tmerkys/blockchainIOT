"""E2 latency ablation, interleaved (v3): rounds of variants in random order, one batch at a time.

    python experiments/e2_run.py --wifi controlled --variants V0,V1,V2,V3 --n 30 --batch 5 --seed 1
    python experiments/e2_run.py --wifi default    --variants V0,V3       --n 30 --batch 3 --seed 2
    python experiments/e2_run.py --wifi controlled --variants V3cc        --n 30 --batch 5 --seed 3

Author's design (docs/decisions.md, E2): variants are INTERLEAVED (each round runs every
variant once, in a fresh seeded random order, until each has n vouchers), so drift over
the day hits all variants alike; round and order are columns. Never in parallel: one
batch at a time. Each batch is one device session, so its run 1 is a session's FIRST
voucher (the false-meter_mismatch rate is reported for first vs later vouchers).

Variants (gateways from experiments/e2_stack.py; device overlays on the Pi):
  V0    legacy v2: ~/iotpay-v2 (results-v2 code, its own .env incl. the throwaway legacy
        merchant key), gateway :8010
  V1    v3 + separate merchant, plain HTTP, receipts off       ~/iotpay/.env.e2.V1, :8011
  V2    + TLS (mTLS to the merchant), receipts off             ~/iotpay/.env.e2.V2, :8012
  V3    + signed response (full v3)                            ~/iotpay/.env.e2.V3, :8013
  V3cc  V3 with the device on ~/iotpay/venv-coincurve (sensitivity, run last, never pooled)
WiFi only (`--expect-iface wlan0`); the Pi's Ethernet is disconnected for the run (nmcli) and
restored afterwards. `--wifi` states which power-saving setting the batch REQUIRES; the
script refuses to start if the Pi is not in it.
"""

from __future__ import annotations

import argparse
import csv
import random
import shlex
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments.e2_stack import GATEWAYS, channels  # noqa: E402
from experiments.runner import RECORD_COLUMNS, git, say, ssh, stream_batch  # noqa: E402
from shared.tls import get_json  # noqa: E402

PI = {
    "V0": {"repo": "~/iotpay-v2", "overlay": None, "python": "~/iotpay/venv/bin/python", "gateway": "V0"},
    "V1": {"repo": "~/iotpay", "overlay": ".env.e2.V1", "python": "./venv/bin/python", "gateway": "V1"},
    "V2": {"repo": "~/iotpay", "overlay": ".env.e2.V2", "python": "./venv/bin/python", "gateway": "V2"},
    "V3": {"repo": "~/iotpay", "overlay": ".env.e2.V3", "python": "./venv/bin/python", "gateway": "V3"},
    "V3cc": {"repo": "~/iotpay", "overlay": ".env.e2.V3", "python": "./venv-coincurve/bin/python", "gateway": "V3"},
}
# nmcli prints the setting as a word (or, on some versions, its number): 2/disable = off,
# 3/enable = on, 0/default = the system default (on).
WIFI_EXPECT = {"controlled": {"2", "disable"}, "default": {"3", "enable", "0", "default"}}
META = ["e2_session", "variant", "round", "order_in_round", "batch_index", "wifi_setting", "wifiPowersave",
        "cpuGovernor", "commit", "piCommit", "piRepo", "gatewayPort", "contract", "channel", "startedUtc", "seed"]


def pi_conditions() -> dict[str, str]:
    ps = ssh('nmcli -g 802-11-wireless.powersave connection show "$(nmcli -g GENERAL.CONNECTION device show wlan0)"').strip()
    gov = "/".join(sorted(set(ssh("cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor").split())))
    return {"wifiPowersave": ps, "cpuGovernor": gov}


def wifi_only() -> bool:
    """Disconnect eth0 if it is up (so the route to the gateway is wlan0); return whether to restore it."""
    states = dict(l.split(":", 1) for l in ssh("nmcli -t -f DEVICE,STATE device").splitlines() if ":" in l)
    if states.get("eth0") == "connected":
        say("  disconnecting the Pi's eth0 for a WiFi-only run")
        ssh("sudo -n nmcli --wait 30 device disconnect eth0", timeout=60)
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E2 interleaved latency ablation (v3).")
    ap.add_argument("--wifi", choices=sorted(WIFI_EXPECT), required=True)
    ap.add_argument("--variants", default="V0,V1,V2,V3")
    ap.add_argument("--n", type=int, default=30, help="vouchers per variant")
    ap.add_argument("--batch", type=int, default=5, help="vouchers per batch (= per session)")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--gap-min", type=float, default=2.0)
    ap.add_argument("--gap-max", type=float, default=4.0)
    ap.add_argument("--allow-governor", action="store_true", help="dry runs only: do not require 'performance'")
    ap.add_argument("--results-dir", type=Path, default=REPO_ROOT / "experiments" / "results")
    args = ap.parse_args(argv)

    variants = args.variants.split(",")
    if args.n % args.batch:
        raise SystemExit("--n must be a multiple of --batch")
    rounds = args.n // args.batch
    ch = channels()
    rng = random.Random(args.seed)

    # --- preflight --------------------------------------------------------------------
    cond = pi_conditions()
    say(f"Pi: wifi powersave={cond['wifiPowersave']} governor={cond['cpuGovernor']}")
    if cond["wifiPowersave"] not in WIFI_EXPECT[args.wifi]:
        raise SystemExit(f"--wifi {args.wifi} needs powersave in {sorted(WIFI_EXPECT[args.wifi])}, "
                         f"the Pi has {cond['wifiPowersave']}")
    if cond["cpuGovernor"] != "performance" and not args.allow_governor:
        raise SystemExit(f"Pi governor is {cond['cpuGovernor']}; set 'performance' first")
    head = git("rev-parse", "--short", "HEAD") + ("-dirty" if git("status", "--porcelain", "--untracked-files=no") else "")
    pi_heads = {v: ssh(f"cd {PI[v]['repo']} && git rev-parse --short HEAD").strip() for v in variants}
    for v in variants:
        g = GATEWAYS[PI[v]["gateway"]]
        h = get_json(f"{g['scheme']}://127.0.0.1:{g['port']}/health", timeout=15)
        if h.get("status") != "ok":
            raise SystemExit(f"{v}: gateway :{g['port']} is {h.get('status')}")
    restore_eth0 = wifi_only()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    session = f"{stamp}-{uuid.uuid4().hex[:6]}"
    out = args.results_dir / f"e2_{args.wifi}_{'-'.join(variants)}_{session}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    say(f"E2 {session}: {variants} x {rounds} rounds x {args.batch} = n {args.n} each, wifi {args.wifi} -> {out.name}")
    batch_index = 0
    try:
        with out.open("x", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=META + RECORD_COLUMNS + ["variant_extra"], extrasaction="ignore")
            w.writeheader()
            for rnd in range(1, rounds + 1):
                order = variants[:]
                rng.shuffle(order)
                cond = pi_conditions()  # recorded per round, so a mid-run change shows up
                for pos, v in enumerate(order, 1):
                    batch_index += 1
                    p, g = PI[v], GATEWAYS[PI[v]["gateway"]]
                    seed = rng.randrange(2**31)
                    tag = f"e2-{session}-{v}-r{rnd}"
                    src = f"set -a && . ./{p['overlay']} && set +a && " if p["overlay"] else ""
                    cmd = (f"cd {p['repo']} && {src}{p['python']} device/run_batch.py --n {args.batch} "
                           f"--expect-iface wlan0 --gap-min {args.gap_min} --gap-max {args.gap_max} "
                           f"--timeout 150 --seed {seed} --tag {shlex.quote(tag)}")
                    say(f"  round {rnd}/{rounds}  {pos}/{len(order)}  {v}  (:{g['port']})")
                    meta = {"e2_session": session, "variant": v, "round": rnd, "order_in_round": pos,
                            "batch_index": batch_index, "wifi_setting": args.wifi, **cond, "commit": head,
                            "piCommit": pi_heads[v], "piRepo": p["repo"], "gatewayPort": g["port"],
                            "contract": ch["v2_contract"] if v == "V0" else ch["v3_contract"],
                            "channel": ch["channels"]["V3" if v == "V3cc" else v],
                            "startedUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "seed": seed}
                    for rec in stream_batch(cmd, host=None):
                        w.writerow({**meta, **{k: rec.get(k) for k in RECORD_COLUMNS}})
                        fh.flush()
    finally:
        if restore_eth0:
            say("  restoring the Pi's eth0")
            ssh("sudo -n nmcli --wait 30 device connect eth0", timeout=60)
    say(f"done: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
