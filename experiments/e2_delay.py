"""First-request delay injection (v3, hold path, runs ON THE PI): where does the merchant's
0.25 s timing allowance break?

    ./venv/bin/python experiments/e2_delay.py --delay-ms 200 [--sessions 1] [--vouchers 3] [--dt 2.0]

Per session: GET /channel (opens/primes the TLS connection, as every device does), start a new
meter session, then for the FIRST voucher only add `tc qdisc replace dev wlan0 root netem delay
<d>ms` (egress), send it on the hold path, and remove the qdisc (`tc qdisc del dev wlan0 root`,
back to the kernel default). The remaining vouchers go `--dt` s apart without delay.

Why the first request: the merchant anchors a new session's window at the moment the first
countersign request reaches it, minus one nominal tick (docs/decisions.md F3-H). A late first
request moves that anchor late, so from the SECOND voucher on the merchant measures ~d x power
less than the device (docs/ai_errors.md #16; the first voucher itself always matches, #14).

One JSON line per session on stdout: delay, session index, per-voucher outcomes, the voucher at
which the merchant refused (if any), its reason text, and the first voucher's round trip.
Requires passwordless sudo for /usr/sbin/tc (docs/measurements.md). Hold path: no transaction.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "device", REPO_ROOT / "shared"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

IFACE = "wlan0"


def tc(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sudo", "-n", "/usr/sbin/tc", *args], capture_output=True, text=True)


def clear_qdisc() -> None:
    tc("qdisc", "del", "dev", IFACE, "root")  # fails harmlessly if only the default is there


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--delay-ms", type=int, required=True)
    ap.add_argument("--sessions", type=int, default=1)
    ap.add_argument("--vouchers", type=int, default=3, help="per session; the first one is delayed")
    ap.add_argument("--dt", type=float, default=2.0, help="seconds between vouchers (profile tick)")
    a = ap.parse_args()

    from agent import AgentConfig, DeviceAgent, load_account, meter_for
    from receipt import check_pinned_against_channel, pinned_gateway
    from run_tick import load_env
    from transport.http_client import GatewayError, transport_from_env

    env = load_env()
    config = AgentConfig.from_env()
    profile = config.profile
    t = transport_from_env(env)
    state = t.channel_state(config.channel)
    check_pinned_against_channel(pinned_gateway(env), state)
    agent = DeviceAgent(account=load_account(), config=config, transport=t)
    agent.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    meter = meter_for(config, power_kw=profile.simulator.power_kw, tick_seconds=profile.simulator.tick_seconds,
                      seed=secrets.randbelow(2**31))
    clear_qdisc()
    try:
        for s in range(1, a.sessions + 1):
            if s > 1:  # sessions on one channel at least one tick apart (docs/decisions.md)
                time.sleep(profile.simulator.tick_seconds + 1.0)
            t.channel_state(config.channel)  # what a device does before a session: primes connection + paid
            meter.start_session()
            agent.cumulative_amount = agent.settled_baseline
            outcomes, refused_at, reason, first_rtt = [], None, "", None
            for i in range(1, a.vouchers + 1):
                if i > 1:
                    time.sleep(a.dt)
                signed = agent.handle_event(meter.tick())
                if i == 1 and a.delay_ms > 0:
                    r = tc("qdisc", "replace", "dev", IFACE, "root", "netem", "delay", f"{a.delay_ms}ms")
                    if r.returncode != 0:
                        raise SystemExit(f"tc failed: {r.stderr.strip()}")
                started = time.perf_counter()
                try:
                    t.send(signed, hold=True)
                    outcomes.append("accepted")
                except GatewayError as exc:
                    text = str(exc)
                    code = next((c for c in ("meter_mismatch", "implausible_rate", "clock_skew", "stale_nonce",
                                             "amount_mismatch") if c in text), "other")
                    outcomes.append(code)
                    refused_at, reason = i, text[:240]
                finally:
                    if i == 1:
                        first_rtt = round((time.perf_counter() - started) * 1000, 3)
                        if a.delay_ms > 0:
                            clear_qdisc()
                if refused_at:
                    break
            print(json.dumps({"delay_ms": a.delay_ms, "session": s, "channel": config.channel,
                              "outcomes": "/".join(outcomes), "refused_at": refused_at, "reason": reason,
                              "first_rtt_ms": first_rtt, "vouchers": a.vouchers, "dt": a.dt,
                              "meter_units_last": int(signed.event.cumulative_mwh)}), flush=True)
    finally:
        clear_qdisc()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
