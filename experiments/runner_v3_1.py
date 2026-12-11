"""v3.1 G4 runner: P1 (settle per tick, interleaved), P2 (channel mode), P6 (sequential burst).

    python experiments/runner_v3_1.py provision --block P1 --max-spend-wei N     # opens the block's channels
    python experiments/runner_v3_1.py p1 --rounds 10 --batch 3 --seed 11 --max-spend-wei N
    python experiments/runner_v3_1.py p2 --ticks 50 --max-spend-wei N
    python experiments/runner_v3_1.py p6 --n 30 --max-spend-wei N
    python experiments/runner_v3_1.py close --block P1 --max-spend-wei N         # one held tick + close() per channel

Gateways: experiments/p1_stack.py (one per profile pair). Device side on the Pi over SSH, one
process per batch, with the pair's overlay (~/iotpay/.env.g4.<pair>) and CHANNEL_ADDRESS set for
the call: ev / toll / agent run `device/run_batch.py` (P1), `device/run_channel.py` (P2, close);
sensor runs `device/run_buyer.py`; P6 runs `device/run_load.py` (gap 0, sequential gateway).

P1 design (docs/experiment-day-v3_1.md §1-2): per round a seeded random order of the four
profiles, one batch of `--batch` runs each (= one device session), random gap 2-4 s between runs;
never anything in parallel; at least one nominal tick + 1 s between two sessions on one channel
(docs/decisions.md). Every row: profile, merchant_location, tls, wifiPowersave, cpuGovernor, the
PC and Pi commits and the code hash, idle_pairs, round, order.

STOP rules (author, 2026-12-02): the block stops when more than 2 honest vouchers in it were
refused, at the first honest voucher that failed otherwise (reverted, unreachable, error,
unconfirmed receipt, wrong interface), when the Pi's conditions change, or before a batch whose
projected spend would pass --max-spend-wei (fees counted from the receipts; L1 fee included).
Outputs: experiments/results/v31_<block>_<utc>.csv (append-only, one row per voucher).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import shlex
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from experiments import p1_stack as stack  # noqa: E402
from experiments.runner import RECORD_COLUMNS, ssh_argv, stream_batch  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

P1_PAIRS = ("ev", "toll", "sensor", "agent")
BUYER_COLUMNS = ["offer_ms", "t_reading_verify_ms", "latency_from_post_ms", "sensor_fault", "t_rel_s", "session"]
META = ["g4_session", "block", "pair", "round", "order_in_round", "batch_index", "idle_pairs", "wifiPowersave",
        "cpuGovernor", "commit", "piCommit", "codeSha", "gatewayPort", "contract", "channel", "chainId", "startedUtc",
        "seed", "sensor_instance", "mode"]
HONEST_OK = {"ok", "held"}
FAIL_NOW = {"reverted", "unreachable", "error", "unconfirmed", "wrong_iface", "not_submitted", "buyer_refused"}


def say(msg: str) -> None:
    print(msg, flush=True)


def fee_of(rec: dict[str, Any]) -> int:
    try:
        l1 = rec.get("l1Fee") or 0
        l1 = int(l1, 0) if isinstance(l1, str) else int(l1)
        return int(rec.get("gasUsed") or 0) * int(rec.get("effectiveGasPrice") or 0) + l1
    except (TypeError, ValueError):
        return 0


def block_channels(block: str) -> dict[str, dict[str, Any]]:
    d = stack.load_channels()["blocks"].get(block)
    if not d:
        raise SystemExit(f"no channels for {block}: run `provision --block {block}` first")
    return {c["pair"]: c for c in d["channels"]}


def pi_cmd(pair: str, channel: str, script: str) -> str:
    return (f"cd {stack.PI_REPO} && set -a && . ./{stack.CFG['overlay_prefix']}.{pair} && set +a && "
            f"export CHANNEL_ADDRESS={shlex.quote(channel)} && ./venv/bin/python {script}")


# --- provisioning (deposits from the pre-flight plan) ----------------------------------------------


def deposits(block: str) -> list[tuple[str, int, str]]:
    from experiments.preflight_v3_1 import P1_RUNS, P2_TICKS, P6_RUNS, deposit

    if block == "P1":
        return [(p, deposit(stack.PAIRS[p]["profile"], P1_RUNS), f"P1 {p}") for p in P1_PAIRS]
    if block == "P2":
        return [(p, deposit(stack.PAIRS[p]["profile"], P2_TICKS), f"P2 {p}") for p in P1_PAIRS]
    if block == "P6":
        return [("ev", deposit("ev_charging_scaled", P6_RUNS), "P6 ev")]
    raise SystemExit(f"provision: {block} (P3: experiments/p3_violations.py provision)")


# --- the common batch loop ----------------------------------------------------------------------


class Block:
    def __init__(self, block: str, max_spend: int, out: Path) -> None:
        self.block, self.max_spend, self.out = block, max_spend, out
        self.spent, self.max_batch_fee, self.honest_refused = 0, 0, 0
        self.ids = stack.code_ids()
        self.cond = stack.pi_conditions()
        self.session = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
        self.fh = out.open("x", newline="", encoding="utf-8")
        self.w = csv.DictWriter(self.fh, fieldnames=META + RECORD_COLUMNS + BUYER_COLUMNS, extrasaction="ignore")
        self.w.writeheader()
        self.fh.flush()
        self.stopped: str | None = None

    def guard(self) -> bool:
        cond = stack.pi_conditions()
        if cond != self.cond:
            self.stopped = f"Pi conditions changed: {self.cond} -> {cond}"
        elif self.spent + max(self.max_batch_fee, 1) > self.max_spend:
            self.stopped = f"--max-spend-wei {self.max_spend}: spent {self.spent}, next batch up to {self.max_batch_fee}"
        return self.stopped is None

    def run(self, pair: str, channel: dict[str, Any], cmd: str, meta: dict[str, Any]) -> list[dict[str, Any]]:
        rows, fee = [], 0
        for rec in stream_batch(cmd, host=None):
            row = {**meta, **rec}
            self.w.writerow(row)
            self.fh.flush()
            rows.append(rec)
            fee += fee_of(rec)
            st = rec.get("status")
            if st == "refused":
                self.honest_refused += 1
            if st in FAIL_NOW and self.stopped is None:
                self.stopped = f"honest voucher failed: {pair} run {rec.get('run')} {st} {rec.get('error') or rec.get('reject_code')}"
        if self.honest_refused > 2 and self.stopped is None:
            self.stopped = f"more than 2 honest vouchers refused in {self.block} ({self.honest_refused})"
        self.spent += fee
        self.max_batch_fee = max(self.max_batch_fee, fee)
        return rows

    def meta(self, pair: str, channel: dict[str, Any], **kw: Any) -> dict[str, Any]:
        return {"g4_session": self.session, "block": self.block, "pair": pair, "idle_pairs": stack.idle_pairs(pair),
                **self.cond, **self.ids, "gatewayPort": stack.PAIRS[pair]["port"], "contract": stack.CFG["v3_contract"],
                "channel": channel["channel"], "chainId": stack.CFG["chain_id"],
                "startedUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "sensor_instance": (f"{pair}:{stack.PAIRS[pair]['merchant_port']}" if pair.startswith("sensor") else None),
                "mode": stack.CFG["mode"], **kw}

    def close(self) -> None:
        self.fh.close()
        say(f"  {self.block}: wrote {self.out.name}; fees {self.spent} wei; honest refused {self.honest_refused}"
            + (f"; STOPPED: {self.stopped}" if self.stopped else ""))


def p1(a: argparse.Namespace) -> int:
    ch = block_channels("P1")
    rng = random.Random(a.seed)
    out = RESULTS_DIR(a) / f"v31_P1_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
    b = Block("P1", a.max_spend_wei, out)
    last_end: dict[str, float] = {}
    idx = 0
    try:
        for rnd in range(1, a.rounds + 1):
            order = list(a.pairs.split(",")) if a.pairs else list(P1_PAIRS)
            rng.shuffle(order)
            for pos, pair in enumerate(order, 1):
                if not b.guard():
                    raise StopIteration
                prof = get_profile(stack.PAIRS[pair]["profile"])
                wait = last_end.get(pair, 0) + prof.simulator.tick_seconds + 1.0 - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                idx += 1
                seed = rng.randrange(2**31)
                script = "device/run_buyer.py" if pair == "sensor" else "device/run_batch.py"
                cmd = pi_cmd(pair, ch[pair]["channel"],
                             f"{script} --n {a.batch} --expect-iface {stack.CFG['expect_iface']} --gap-min 2 --gap-max 4 "
                             f"--timeout 150 --seed {seed} --tag g4-P1-{b.session}-{pair}-r{rnd}")
                say(f"  P1 round {rnd}/{a.rounds} {pos}/{len(order)} {pair}")
                b.run(pair, ch[pair], cmd, b.meta(pair, ch[pair], round=rnd, order_in_round=pos, batch_index=idx,
                                                     seed=seed))
                last_end[pair] = time.monotonic()
                if b.stopped:
                    raise StopIteration
    except StopIteration:
        pass
    finally:
        b.close()
    return 2 if b.stopped else 0


def RESULTS_DIR(a: argparse.Namespace) -> Path:  # noqa: N802
    d = Path(a.results_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def p6(a: argparse.Namespace) -> int:
    ch = block_channels("P6")["ev"]
    out = RESULTS_DIR(a) / f"v31_P6_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
    b = Block("P6", a.max_spend_wei, out)
    try:
        if b.guard():
            seed = random.Random(a.seed).randrange(2**31)
            cmd = pi_cmd("ev", ch["channel"], f"device/run_load.py --device-index 0 --n {a.n} "
                                                f"--gap-min 0 --gap-max 0 --expect-iface {stack.CFG['expect_iface']} "
                                                f"--seed {seed} --tag g4-P6-{b.session}")
            b.run("ev", ch, cmd, b.meta("ev", ch, round=1, order_in_round=1, batch_index=1, seed=seed))
    finally:
        b.close()
    return 2 if b.stopped else 0


# --- P2: channel mode -------------------------------------------------------------------------------

P2_FIELDS = ["tag", "kind", "status", "nonce", "cumulativeUnits", "cumulativeAmount", "t0_wall", "signing_ms",
             "rtt_ms", "merchant_ms", "merchant_tls", "tls", "receipt", "t_receipt_verify_ms", "receipt_sign_ms",
             "reject_code", "txHash", "gasUsed", "l1Fee", "effectiveGasPrice", "blockNumber", "profile", "channel",
             "offer_ms", "t_reading_verify_ms", "error"]


def p2(a: argparse.Namespace) -> int:
    ch = block_channels("P2")
    out = RESULTS_DIR(a) / f"v31_P2_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
    ids, cond = stack.code_ids(), stack.pi_conditions()
    session = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    spent, stopped = 0, None
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["g4_session", "block", "pair", "idle_pairs", "wifiPowersave", "cpuGovernor",
                                           "commit", "piCommit", "codeSha", "gatewayPort", "contract", "chainId",
                                           "sensor_instance", "mode", "merchant_location"] + P2_FIELDS,
                           extrasaction="ignore")
        w.writeheader()
        order = list(P1_PAIRS)
        random.Random(a.seed).shuffle(order)
        for pair in order:
            if stack.pi_conditions() != cond:
                stopped = "Pi conditions changed"
                break
            if spent > a.max_spend_wei:
                stopped = "spend cap"
                break
            c = ch[pair]
            tag = f"g4-P2-{session}-{pair}"
            if pair == "sensor":
                cmd = pi_cmd(pair, c["channel"], f"device/run_buyer.py --n {a.ticks} --hold --close-at-end "
                                                 f"--gap-min 0 --gap-max 0 --expect-iface {stack.CFG['expect_iface']} "
                                                 f"--tag {tag}")
            else:
                remote = f"/tmp/{tag}.csv"
                cmd = (pi_cmd(pair, c["channel"], f"device/run_channel.py --ticks {a.ticks} --realtime --csv {remote} "
                                                  f"--tag {tag} >&2") + f"; cat {remote}")
            say(f"  P2 {pair}: {a.ticks} held ticks then close()")
            r = subprocess.run(ssh_argv(cmd), capture_output=True, timeout=1800)
            text = r.stdout.decode("utf-8")
            base = {"g4_session": session, "block": "P2", "pair": pair, "idle_pairs": stack.idle_pairs(pair), **cond,
                    **ids, "gatewayPort": stack.PAIRS[pair]["port"], "contract": stack.CFG["v3_contract"],
                    "chainId": stack.CFG["chain_id"], "mode": stack.CFG["mode"], "channel": c["channel"],
                    "sensor_instance": f"{pair}:{stack.PAIRS[pair]['merchant_port']}" if pair == "sensor" else None}
            rows: list[dict[str, Any]] = []
            if pair == "sensor":
                for line in text.splitlines():
                    if line.startswith("{"):
                        rec = json.loads(line)
                        if rec.get("kind") == "close":
                            rows.append({**rec, "kind": "closed" if rec["status"] == "closed" else rec["status"]})
                        else:
                            rows.append({**rec, "kind": "held" if rec["status"] == "held" else "refused",
                                         "cumulativeUnits": rec.get("nonce"), "tag": tag})
            else:
                rows = list(csv.DictReader(io.StringIO(text)))
            for row in rows:
                w.writerow({**base, **row})
                spent += fee_of(row) if row.get("kind") in ("closed", "close") else 0
            fh.flush()
            refused = [x for x in rows if x.get("kind") not in ("held", "closed")]
            closed = [x for x in rows if x.get("kind") == "closed"]
            say(f"    {len(rows)} rows, {len(closed)} close, refused/other {len(refused)}")
            if refused or not closed:
                stopped = f"{pair}: honest channel-mode run refused or not closed ({r.stderr.decode('utf-8')[-300:]})"
                break
    say(f"  P2: wrote {out.name}; close fees {spent} wei" + (f"; STOPPED: {stopped}" if stopped else ""))
    return 2 if stopped else 0


def close_block(a: argparse.Namespace) -> int:
    """After P1 / P6: one more tick per channel, sent with close() (refunds the unused deposit). The
    close row goes to experiments/results/v31_close_<block>_<utc>.csv."""
    ch = block_channels(a.block)
    out = RESULTS_DIR(a) / f"v31_close_{a.block}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
    ok = True
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["block", "pair", "channel", "mode"] + P2_FIELDS, extrasaction="ignore")
        w.writeheader()
        for pair, c in ch.items():
            tag = f"g4-close-{a.block}-{pair}-{uuid.uuid4().hex[:4]}"
            if pair.startswith("sensor"):
                cmd = pi_cmd(pair, c["channel"], f"device/run_buyer.py --n 1 --hold --close-at-end --tag {tag}")
            else:
                remote = f"/tmp/{tag}.csv"
                cmd = pi_cmd(pair, c["channel"], f"device/run_channel.py --ticks 1 --csv {remote} --tag {tag} >&2") + \
                    f"; cat {remote}"
            time.sleep(get_profile(c["profile"]).simulator.tick_seconds + 1.0)
            r = subprocess.run(ssh_argv(cmd), capture_output=True, timeout=600)
            text = r.stdout.decode("utf-8")
            rows = ([json.loads(x) for x in text.splitlines() if x.startswith("{")] if pair.startswith("sensor")
                    else list(csv.DictReader(io.StringIO(text))))
            for row in rows:
                if pair.startswith("sensor") and row.get("kind") == "close":
                    row["kind"] = "closed" if row["status"] == "closed" else row["status"]
                w.writerow({"block": a.block, "pair": pair, "channel": c["channel"], "mode": stack.CFG["mode"], **row})
            closed = [x for x in rows if x.get("kind") == "closed"]
            ok &= bool(closed)
            say(f"  close {a.block} {pair}: {'closed ' + str(closed[0].get('txHash')) if closed else 'NOT CLOSED'}")
            if not closed:
                say(r.stderr.decode("utf-8")[-400:])
    return 0 if ok else 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 G4 runner (P1, P2, P6).")
    ap.add_argument("--results-dir", default=str(REPO_ROOT / "experiments" / "results"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("provision")
    pv.add_argument("--block", required=True)
    pv.add_argument("--max-spend-wei", type=int, required=True)
    s1 = sub.add_parser("p1")
    s1.add_argument("--rounds", type=int, default=10)
    s1.add_argument("--batch", type=int, default=3)
    s1.add_argument("--seed", type=int, required=True)
    s1.add_argument("--max-spend-wei", type=int, required=True)
    s1.add_argument("--pairs", default=None, help="subset of ev,toll,sensor,agent (dry checks only)")
    s2 = sub.add_parser("p2")
    s2.add_argument("--ticks", type=int, default=50)
    s2.add_argument("--seed", type=int, default=21)
    s2.add_argument("--max-spend-wei", type=int, required=True)
    s6 = sub.add_parser("p6")
    s6.add_argument("--n", type=int, default=30)
    s6.add_argument("--seed", type=int, default=61)
    s6.add_argument("--max-spend-wei", type=int, required=True)
    sc = sub.add_parser("close")
    sc.add_argument("--block", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "provision":
        stack.open_channels(a.block, deposits(a.block), a.max_spend_wei)
        return 0
    return {"p1": p1, "p2": p2, "p6": p6, "close": close_block}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
