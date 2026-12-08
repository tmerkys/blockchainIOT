"""v3.1 G4 P3: one violation trial for a buyer-first profile (toll_scaled, agent_compute_scaled), on the Pi.

    ./venv/bin/python device/run_violation.py rate --factor 1.778 --stop-codes implausible_rate --max-seconds 120
    ./venv/bin/python device/run_violation.py rate --factor 1.778 --idle-first 41 ...   # toll, full bucket
    ./venv/bin/python device/run_violation.py overclaim --pct 8 --after 60

HOLD PATH ONLY: no voucher of a trial is ever submitted, so no transaction is sent. One fresh
channel per trial (CHANNEL_ADDRESS, set by experiments/p3_violations.py).

rate       The device's meter runs at `factor` x the profile's nominal rate (toll: 160 km/h =
           90 x 1.778; agent: 2 req/s = 0.5 x 4, 0.9 req/s = 0.5 x 1.8), honestly signed, every tick
           held. Runs until a refusal whose code is in --stop-codes, or --max-seconds. Refusals with
           other codes (e.g. the attestor's meter_mismatch) are recorded and the trial CONTINUES, so
           both the first refusing layer and the time to the planned code are measured.
           --idle-first S: one honest tick at the nominal rate first, then S seconds idle, then a new
           session at `factor` (the gateway's bucket is full by then).
overclaim  Honest ticks at the nominal rate up to --after, then ONE device-signed voucher claiming
           int(count x (1 + pct/100)) (at least +1) units. Stops after it.

stdout: one JSON line per voucher ({"kind": "voucher", ...}) and a final {"kind": "summary", ...}.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parent / "shared"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from agent import AgentConfig, DeviceAgent, load_account  # noqa: E402
from run_batch import reject_code_of  # noqa: E402
from run_tick import load_env  # noqa: E402
from sensor import SegmentCounter  # noqa: E402
from transport.http_client import GatewayError, transport_from_env  # noqa: E402

LAYER = {"implausible_rate": "gateway", "budget_exceeded": "gateway", "exceeds_deposit": "gateway",
         "serviceRef_mismatch": "gateway", "amount_mismatch": "gateway", "stale_nonce": "gateway",
         "meter_mismatch": "attestor", "clock_skew": "attestor", "session_reused": "attestor"}


def layer_of(code: str | None) -> str:
    return "none" if code is None else LAYER.get(code, "other")


def counter(profile: Any, factor: float, seed: int | None) -> SegmentCounter:
    s = profile.simulator
    if s.kind not in ("segment_counter", "request_counter"):
        raise SystemExit(f"{profile.id}: run_violation is for counter profiles (toll, agent)")
    charger = dataclasses.replace(profile.charger(), power_kw=profile.charger().power_kw * factor)
    return SegmentCounter(charger=charger, tick_seconds=s.tick_seconds / factor, meter_noise=s.meter_noise, seed=seed)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P3 violation trial (toll / agent), hold path only.")
    ap.add_argument("case", choices=["rate", "overclaim"])
    ap.add_argument("--factor", type=float, default=1.0)
    ap.add_argument("--idle-first", type=float, default=None)
    ap.add_argument("--stop-codes", default="implausible_rate,budget_exceeded")
    ap.add_argument("--max-seconds", type=float, default=120.0)
    ap.add_argument("--pct", type=float, default=0.0)
    ap.add_argument("--after", type=int, default=0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--timeout", type=float, default=30.0)
    a = ap.parse_args(argv)

    env = load_env()
    config = AgentConfig.from_env()
    profile = config.profile
    transport = transport_from_env(env, timeout=a.timeout)
    state = transport.channel_state(config.channel)  # keep-alive connection, gateway primes paid + deposit
    if not state.get("exists") or state.get("closed"):
        raise SystemExit(f"channel {config.channel} is missing or closed")
    agent = DeviceAgent(account=load_account(), config=config, transport=transport)
    agent.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    stop = set(filter(None, a.stop_codes.split(",")))
    out: list[dict[str, Any]] = []
    t_start = time.monotonic()
    phase_start = t_start

    def send(event: Any, phase: str, true_units: int) -> dict[str, Any]:
        signed = agent.handle_event(event)
        rec: dict[str, Any] = {"kind": "voucher", "phase": phase, "i": len(out) + 1, "nonce": signed.voucher.nonce,
                               "true_units": true_units, "claimed_units": event.cumulative_mwh,
                               "cumulativeAmount": str(signed.voucher.cumulativeAmount),
                               "t_rel_s": round(time.monotonic() - t_start, 3),
                               "t_phase_s": round(time.monotonic() - phase_start, 3)}
        try:
            r = transport.send(signed, hold=True)
            rec.update({"outcome": "held" if r.get("held") else "accepted_not_held", "code": None, "reason": None})
        except GatewayError as exc:
            code = reject_code_of(exc)
            rec.update({"outcome": "refused", "code": code or f"http_{exc.status}", "reason": str(exc)[:300]})
        rec["layer"] = layer_of(rec["code"])
        rec["rtt_ms"] = round(transport.last_rtt_ns / 1e6, 3) if transport.last_rtt_ns else None
        out.append(rec)
        print(json.dumps(rec, separators=(",", ":")), flush=True)
        print(f"  {rec['phase']:<8} {rec['i']:>3} t={rec['t_phase_s']:7.2f}s claimed {rec['claimed_units']:>4} "
              f"true {true_units:>4}  {rec['outcome']} {rec['code'] or ''}", file=sys.stderr, flush=True)
        return rec

    if a.case == "rate":
        if a.idle_first is not None:
            honest = counter(profile, 1.0, a.seed)
            honest.start_session()
            ev = honest.tick()
            send(ev, "honest", ev.cumulative_mwh)
            time.sleep(a.idle_first)
            # The new session starts from what the channel already owes (the held total), as the
            # gateway and the attestor require (baseline in [first baseline, last amount]); the agent's
            # own baseline only moves on settlement, so set it here (dry run 2026-12-02, ai_errors #42).
            agent.settled_baseline = agent.cumulative_amount
        fast = counter(profile, a.factor, a.seed)
        fast.start_session()  # a new session: the vehicle / agent now runs at `factor`
        phase_start = time.monotonic()
        while time.monotonic() - phase_start < a.max_seconds:
            ev = fast.tick()
            rec = send(ev, "rate", ev.cumulative_mwh)
            if rec["code"] in stop:
                break
    else:
        m = counter(profile, 1.0, a.seed)
        m.start_session()
        for _ in range(a.after):
            ev = m.tick()
            rec = send(ev, "honest", ev.cumulative_mwh)
            if rec["outcome"] != "held":
                break  # an HONEST voucher refused: recorded, the trial is invalid
        else:
            ev = m.tick()
            claimed = max(ev.cumulative_mwh + 1, int(ev.cumulative_mwh * (1 + a.pct / 100.0)))
            phase_start = time.monotonic()
            send(dataclasses.replace(ev, cumulative_mwh=claimed, energy_mwh=claimed - (ev.cumulative_mwh - ev.energy_mwh)),
                 "overclaim", ev.cumulative_mwh)

    refused = [r for r in out if r["outcome"] == "refused"]
    honest_refused = [r for r in refused if r["phase"] == "honest"]
    first = refused[0] if refused else None
    planned = next((r for r in refused if r["code"] in stop), None) if a.case == "rate" else None
    summary = {"kind": "summary", "case": a.case, "factor": a.factor, "idle_first": a.idle_first, "pct": a.pct,
               "after": a.after, "profile": profile.id, "channel": config.channel, "vouchers": len(out),
               "held": sum(r["outcome"] == "held" for r in out), "refused": len(refused),
               "honest_refused": len(honest_refused),
               "first_refusal_code": first["code"] if first else None,
               "first_refusal_layer": first["layer"] if first else None,
               "first_refusal_t_s": first["t_phase_s"] if first else None,
               "planned_code_reached": planned["code"] if planned else None,
               "planned_code_t_s": planned["t_phase_s"] if planned else None,
               "codes": sorted({r["code"] for r in refused}),
               "tls": transport.tls, "seconds": round(time.monotonic() - t_start, 1)}
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
