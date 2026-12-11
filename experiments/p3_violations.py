"""v3.1 G4 P3: violations live, a FRESH channel per trial, hold path only (docs/experiment-day-v3_1.md §3).

    python experiments/p3_violations.py provision --reps 3 --max-spend-wei N   # opens 36 channels (live)
    python experiments/p3_violations.py run --seed 31                          # the trials, one at a time
    python experiments/p3_violations.py verify                                 # paid = 0, nonce = 0 on chain (D4)

Cases (3 repetitions each; expected FIRST layer:code in CASES, recorded next to the outcome). Two
attestor set-ups for the rate checks (author, 2026-12-02): the honest Pi attestor, which refuses an
over-rate itself, and an "attestor agrees" attestor on THIS PC (experiments/rate_attestors.py,
throwaway key, merchant_location = pc_rate_attestor) whose own meter runs at the trial's rate, so
only the gateway layer can refuse (it exists for the case where the attestor agrees).
  toll_scaled           rate_fresh       160 km/h from the first segment (honest Pi operator; cap 120 s)
                        rate_full        one honest segment, idle 41 s, then 160 km/h (honest Pi operator; cap 240 s)
                        rate_fresh_agree / rate_full_agree   the same against the agreeing PC operator
                        over8 / over30   honest to 60 / 10 segments, then claims +8 % / +30 %
  agent_compute_scaled  rate             2 requests/s (honest Pi edge server; cap 60 s)
                        rate_agree       2 requests/s, the PC edge server really serves 2 req/s
                        over8 / over30   honest to 25 / 10 requests, then +8 % / +30 %
                        budget           0.9 requests/s (inside the 1/s limit), the PC edge server really
                                         serves it: only the 40-per-60 s budget can bind (cap 120 s)
  sensor_data_scaled    rate             DISHONEST sensor (D2, `fast`): readings every 0.5 s until refused
  (iotpay-merchant@      over8 / over30   dishonest sensor over-counts (+8 % after 25, +30 % after 10): buyer refuses
   sensorfault, :8121)  badsig           dishonest sensor signs the reading with another key: buyer refuses
For rate / budget cases a refusal by another layer first (the attestor's meter_mismatch) is recorded
and the trial continues to the planned code or the cap, so both are measured. Every trial row
records the layer and code of the FIRST refusal, the planned code's time if reached, and for sensor
trials which sensor instance (address, port) and fault mode were used. ev_charging is not repeated
(decision D3: v3 E4 fresh-channel results). Deposits stay locked (D4); `verify` reads every P3
channel from the chain and requires paid = 0, nonce = 0, not closed.
Output: experiments/results/v31_P3_<utc>.csv (one row per trial) and v31_P3_vouchers_<utc>.jsonl.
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

from experiments import p1_stack as stack  # noqa: E402
from experiments.runner import ssh_argv  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

DEPOSIT_UNITS = 200  # far above any trial's claims, so `exceeds_deposit` can never mask the tested refusal
CASES: dict[str, dict[str, Any]] = {
    # honest attestor: it refuses first (meter_mismatch); the trial runs on to the gateway's code
    "toll.rate_fresh": {"pair": "toll", "args": "rate --factor 1.7778 --max-seconds 120", "expect": "attestor:meter_mismatch"},
    "toll.rate_full": {"pair": "toll", "args": "rate --factor 1.7778 --idle-first 41 --max-seconds 240",
                       "expect": "attestor:meter_mismatch"},
    # attestor agrees (PC-local, MERCHANT_RATE_SWITCH): only the gateway's rate limit can refuse
    "toll.rate_fresh_agree": {"pair": "tollrate", "rate": 160 / 90, "args": "rate --factor 1.7778 --max-seconds 120",
                              "expect": "gateway:implausible_rate"},
    "toll.rate_full_agree": {"pair": "tollrate", "rate": 160 / 90,
                             "args": "rate --factor 1.7778 --idle-first 41 --max-seconds 240",
                             "expect": "gateway:implausible_rate"},
    "toll.over8": {"pair": "toll", "args": "overclaim --pct 8 --after 60", "expect": "attestor:meter_mismatch"},
    "toll.over30": {"pair": "toll", "args": "overclaim --pct 30 --after 10", "expect": "attestor:meter_mismatch"},
    "agent.rate": {"pair": "agent", "args": "rate --factor 4 --max-seconds 60", "expect": "attestor:meter_mismatch"},
    "agent.rate_agree": {"pair": "agentrate", "rate": 4.0, "args": "rate --factor 4 --max-seconds 60",
                         "expect": "gateway:implausible_rate"},
    "agent.over8": {"pair": "agent", "args": "overclaim --pct 8 --after 25", "expect": "attestor:meter_mismatch"},
    "agent.over30": {"pair": "agent", "args": "overclaim --pct 30 --after 10", "expect": "attestor:meter_mismatch"},
    # redesigned (author, 2026-12-02): 0.9 req/s is inside the 1 req/s limit and the edge server really
    # serves it, so only the budget (40 requests per sliding 60 s) can bind: refusal at request 41
    "agent.budget": {"pair": "agentrate", "rate": 1.8,
                     "args": "rate --factor 1.8 --stop-codes budget_exceeded,implausible_rate --max-seconds 120",
                     "expect": "gateway:budget_exceeded"},
    "sensor.rate": {"pair": "sensorfault", "fault": {"mode": "fast"}, "buyer": "--n 60 --gap-min 0.5 --gap-max 0.5",
                    "expect": "gateway:implausible_rate"},
    "sensor.over8": {"pair": "sensorfault", "fault": {"mode": "overcount", "pct": 8, "after": 25},
                     "buyer": "--n 30 --gap-min 0 --gap-max 0", "expect": "device:count_mismatch"},
    "sensor.over30": {"pair": "sensorfault", "fault": {"mode": "overcount", "pct": 30, "after": 10},
                      "buyer": "--n 15 --gap-min 0 --gap-max 0", "expect": "device:count_mismatch"},
    "sensor.badsig": {"pair": "sensorfault", "fault": {"mode": "wrong_key"}, "buyer": "--n 3 --gap-min 0 --gap-max 0",
                      "expect": "device:bad_sensor_signature"},
}
FIELDS = ["trial_order", "case", "rep", "pair", "profile", "channel", "open_tx", "expected", "outcome",
          "first_refusal_layer", "first_refusal_code", "first_refusal_t_s", "planned_code_reached", "planned_code_t_s",
          "matches_expected", "vouchers", "held", "refused", "honest_refused", "codes", "sensor_instance",
          "sensor_fault", "seconds", "seed", "idle_pairs", "wifiPowersave", "cpuGovernor", "commit", "piCommit",
          "codeSha", "gatewayPort", "contract", "chainId", "tls", "merchant_location", "attestor_rate_factor", "mode",
          "utc"]
BUYER_LAYER = {"bad_sensor_signature", "count_mismatch", "reading_hash_mismatch", "wrong_tower", "wrong_channel",
               "serviceRef_mismatch_buyer", "bad_deadline", "amount_mismatch_buyer"}


def say(msg: str) -> None:
    print(msg, flush=True)


def provision(reps: int, max_spend: int, only: list[str] | None = None) -> None:
    wanted = []
    for case, c in CASES.items():
        if only and case not in only:
            continue
        prof = get_profile(stack.PAIRS[c["pair"]]["profile"])
        dep = DEPOSIT_UNITS * prof.price_wei // prof.price_per_units
        wanted += [(c["pair"], dep, f"{case} rep {r}") for r in range(reps)]
    stack.open_channels("P3", wanted, max_spend)


def trials() -> list[dict[str, Any]]:
    d = stack.load_channels()["blocks"].get("P3")
    if not d:
        raise SystemExit("no P3 channels: run `provision` first")
    out = []
    for c in d["channels"]:
        case, _, rep = c["label"].partition(" rep ")
        out.append({**c, "case": case, "rep": int(rep)})
    return out


def run(seed: int, only: list[str] | None) -> int:
    ts = trials()
    if only:
        ts = [t for t in ts if t["case"] in only]
    random.Random(seed).shuffle(ts)
    ids = stack.code_ids()
    cond0 = stack.pi_conditions()
    ms = stack.merchants()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    res = stack.RESULTS if stack.CFG["mode"] == "live" else Path(stack.CFG.get("results_dir", stack.STATE_DIR))
    res.mkdir(parents=True, exist_ok=True)
    out, raw = res / f"v31_P3_{stamp}.csv", res / f"v31_P3_vouchers_{stamp}.jsonl"
    stop = None
    with out.open("x", newline="", encoding="utf-8") as fh, raw.open("x", encoding="utf-8") as rf:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for i, t in enumerate(ts, 1):
            cond = stack.pi_conditions()
            if cond != cond0:
                stop = f"Pi conditions changed before trial {i}: {cond}"
                break
            c = CASES[t["case"]]
            pair = c["pair"]
            tseed = random.Random(seed * 1000 + i).randrange(2**31)
            base = {"trial_order": i, "case": t["case"], "rep": t["rep"], "pair": pair, "profile": t["profile"],
                    "channel": t["channel"], "open_tx": t["open_tx"], "expected": c["expect"], "seed": tseed,
                    "idle_pairs": stack.idle_pairs(pair), **cond, **ids, "gatewayPort": stack.PAIRS[pair]["port"],
                    "contract": stack.CFG["v3_contract"], "chainId": stack.CFG["chain_id"], "mode": stack.CFG["mode"],
                    "merchant_location": ms[pair]["location"],
                    "utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            say(f"  trial {i}/{len(ts)}: {t['case']} rep {t['rep']}  {t['channel']}")
            if "rate" in c:  # the agreeing attestor's meter runs at the trial's rate on this channel
                stack.merchant_post(pair, "/rate", {"channel": t["channel"], "factor": c["rate"]})
                base["attestor_rate_factor"] = round(c["rate"], 4)
            if "fault" in c:
                f = stack.merchant_post(pair, "/fault", {"channel": t["channel"], **c["fault"]})
                base["sensor_instance"] = f"{f['merchant']}:{stack.PAIRS[pair]['merchant_port']}"
                cmd = (f"cd {stack.PI_REPO} && set -a && . ./{stack.CFG['overlay_prefix']}.{pair} && set +a && "
                       f"export CHANNEL_ADDRESS={shlex.quote(t['channel'])} && ./venv/bin/python device/run_buyer.py "
                       f"{c['buyer']} --hold --stop-on-refusal --max-seconds 120 --seed {tseed} --tag g4-P3-{stamp}-{i}")
            else:
                cmd = (f"cd {stack.PI_REPO} && set -a && . ./{stack.CFG['overlay_prefix']}.{pair} && set +a && "
                       f"export CHANNEL_ADDRESS={shlex.quote(t['channel'])} && ./venv/bin/python device/run_violation.py "
                       f"{c['args']} --seed {tseed}")
            r = subprocess.run(ssh_argv(cmd), capture_output=True, timeout=600)
            lines = [json.loads(x) for x in r.stdout.decode("utf-8").splitlines() if x.startswith("{")]
            for x in lines:
                rf.write(json.dumps({"trial_order": i, "case": t["case"], "rep": t["rep"], **x}) + "\n")
            rf.flush()
            row = {**base, **summarise(c, lines)}
            if not lines:
                row["outcome"] = "no_output"
                say(r.stderr.decode("utf-8")[-500:])
            w.writerow(row)
            fh.flush()
            say(f"      -> first {row.get('first_refusal_layer')}:{row.get('first_refusal_code')} at "
                f"{row.get('first_refusal_t_s')} s; planned {row.get('planned_code_reached')} at "
                f"{row.get('planned_code_t_s')} s; honest refused {row.get('honest_refused')}")
            if row.get("first_refusal_code") is None:
                stop = f"trial {i} {t['case']}: the violation was NOT refused"
                break
            if row.get("honest_refused"):
                stop = f"trial {i} {t['case']}: an honest voucher was refused ({row.get('codes')})"
                break
    say(f"  wrote {out}" + (f"\n  STOPPED: {stop}" if stop else ""))
    return 2 if stop else 0


def summarise(c: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any]:
    if "fault" not in c:
        s = next((x for x in lines if x.get("kind") == "summary"), {})
        first = (f"{s.get('first_refusal_layer')}:{s.get('first_refusal_code')}") if s.get("first_refusal_code") else None
        if s.get("planned_code_reached") is None and s.get("first_refusal_code") == c["expect"].split(":")[1]:
            # overclaim: run_violation marks a planned code only for rate cases; here it is the first refusal
            s["planned_code_reached"], s["planned_code_t_s"] = s["first_refusal_code"], s.get("first_refusal_t_s")
        return {"outcome": "refused" if s.get("refused") else "accepted", "first_refusal_layer": s.get("first_refusal_layer"),
                "first_refusal_code": s.get("first_refusal_code"), "first_refusal_t_s": s.get("first_refusal_t_s"),
                "planned_code_reached": s.get("planned_code_reached"), "planned_code_t_s": s.get("planned_code_t_s"),
                "matches_expected": first == c["expect"], "vouchers": s.get("vouchers"), "held": s.get("held"),
                "refused": s.get("refused"), "honest_refused": s.get("honest_refused"),
                "codes": "|".join(s.get("codes") or []), "tls": s.get("tls"), "seconds": s.get("seconds")}
    # sensor (buyer) trials: the first non-held reading is the refusal
    held = [x for x in lines if x.get("status") == "held"]
    bad = next((x for x in lines if x.get("status") not in ("held",)), None)
    code = bad.get("reject_code") if bad else None
    layer = None
    if bad is not None:
        layer = "device" if bad.get("status") == "buyer_refused" else (
            "gateway" if bad.get("status") == "refused" else bad.get("status"))
    faults = {x.get("sensor_fault") for x in lines if x.get("sensor_fault")}
    planned = c["expect"].split(":")[1]
    return {"outcome": "refused" if bad else "accepted", "first_refusal_layer": layer, "first_refusal_code": code,
            "first_refusal_t_s": bad.get("t_rel_s") if bad else None,
            "planned_code_reached": code if code == planned else None,
            "planned_code_t_s": bad.get("t_rel_s") if bad and code == planned else None,
            "matches_expected": f"{layer}:{code}" == c["expect"], "vouchers": len(lines), "held": len(held),
            "refused": int(bad is not None), "honest_refused": 0, "codes": code or "",
            "sensor_fault": "|".join(sorted(faults)), "tls": (lines[0].get("tls") if lines else None),
            "seconds": lines[-1].get("t_rel_s") if lines else None}


def verify(rpc_var: str | None) -> int:
    """D4: every P3 channel still has paid = 0, nonce = 0 and is open (deposits locked, nothing paid)."""
    from web3 import Web3

    from scripts.m2_setup import load_artifact
    from shared.rpc import rpc_host

    env = stack.env_file()
    url = env.get(rpc_var) if rpc_var else env["RPC_URL"]
    w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 30}))
    c = w3.eth.contract(address=stack.CFG["v3_contract"], abi=load_artifact()[0])
    rows, bad = [], 0
    for t in trials():
        ch = c.functions.channels(Web3.to_checksum_address(t["channel"])).call()
        good = int(ch[5]) == 0 and int(ch[6]) == 0 and not ch[7] and int(ch[4]) == t["deposit_wei"]
        bad += not good
        rows.append({"channel": t["channel"], "case": t["case"], "rep": t["rep"], "deposit": int(ch[4]),
                     "paid": int(ch[5]), "nonce": int(ch[6]), "closed": bool(ch[7]), "ok": good})
    out = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rpcHost": rpc_host(url),
           "contract": stack.CFG["v3_contract"], "channels": len(rows), "not_ok": bad, "rows": rows,
           "locked_deposits_wei": sum(r["deposit"] for r in rows)}
    res = stack.RESULTS if stack.CFG["mode"] == "live" else stack.STATE_DIR
    f = res / f"v31_P3_verify_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    f.write_text(json.dumps(out, indent=2), encoding="utf-8")
    say(f"  P3 channels: {len(rows) - bad}/{len(rows)} with paid = 0, nonce = 0, open; locked "
        f"{out['locked_deposits_wei']} wei; host {out['rpcHost']}; wrote {f.name}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 P3 violations, fresh channel per trial.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("provision")
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--max-spend-wei", type=int, required=True)
    p.add_argument("--only", default=None, help="comma-separated case names")
    r = sub.add_parser("run")
    r.add_argument("--seed", type=int, required=True)
    r.add_argument("--only", default=None, help="comma-separated case names")
    v = sub.add_parser("verify")
    v.add_argument("--rpc-var", default=None, help="env variable of an independent RPC (default RPC_URL)")
    a = ap.parse_args(argv)
    if a.cmd == "provision":
        provision(a.reps, a.max_spend_wei, a.only.split(",") if a.only else None)
        return 0
    if a.cmd == "run":
        return run(a.seed, a.only.split(",") if a.only else None)
    return verify(a.rpc_var)


if __name__ == "__main__":
    raise SystemExit(main())
