"""Why the gateway refused toll at 160 km/h after ~31 s in the full stack, not ~121-130 s (unit level).

    python experiments/p3_bucket_replay.py [--attestor-refuses-at 8.98] [--json-out ...]

Local, no network: the REAL gateway policy (`gateway.policy.ServicePolicy`, profile toll_scaled)
replays the P3 `toll.rate_full` trial (one honest segment, 41 s idle, then one segment every
1 / 0.4444 s = 160 km/h, device timestamps whole seconds) in two modes:

  unit_level   every voucher is committed (the attestor agrees: the "attestor agrees" variant,
               and the unit tests in gateway/test_policy_toll.py)
  full_stack   vouchers are committed only until the attestor's first refusal (`meter_mismatch`,
               measured at --attestor-refuses-at seconds into the fast phase); after it the gateway
               admits with commit=False and nothing is recorded (v3 F3 two-phase, ai_errors #12)

Mechanism: in unit level the bucket drains by the EXCESS over the limit (0.4444 - 0.3611 =
0.0833 seg/s), from its 10.83-segment cap. In the full stack the gateway's channel state freezes at
the last countersigned voucher; each later voucher is priced as everything claimed since then
(growing at the full 0.4444 seg/s), against the frozen tokens plus refill, capped at 10.83, so the
refill above the cap is lost. 10.83 / 0.4444 = 24.4 s after the last accepted voucher.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from gateway.policy import PolicyRejected, ServicePolicy  # noqa: E402
from shared.profiles import get_profile  # noqa: E402

CHANNEL = "0x00000000000000000000000000000000000000AB"
T0, G0, LAT = 1_800_000_000.0, 5_000.0, 0.05


def run(mode: str, *, factor: float, idle: float, attestor_at: float | None, max_s: float = 400.0) -> dict:
    p = get_profile("toll_scaled")
    pol = ServicePolicy(p, paid_of=lambda ch: 0)
    nonce, amount = 0, 0

    def send(session: str, units: int, baseline: int, t: float, commit: bool) -> str | None:
        nonlocal nonce, amount
        fields = {"sessionId": session, "cumulativeUnits": units, "timestamp": int(T0 + t), "segmentId": units}
        v = SimpleNamespace(channel=CHANNEL, nonce=nonce + 1, cumulativeAmount=baseline + p.amount(units),
                            serviceRef=p.service_ref(fields))
        try:
            pol.admit(v, fields, p.id, G0 + t + LAT, commit=commit)
        except PolicyRejected as exc:
            return exc.code
        if commit:
            nonce, amount = nonce + 1, v.cumulativeAmount
        return None

    assert send("trip-1", 1, 0, 0.0, True) is None  # the honest segment
    start = idle
    base = amount
    seg_s = 90.0 / 3.6 / p.simulator.segment_m * factor  # segments per second at factor x 90 km/h
    per = 1.0 / seg_s
    k, last_commit_t = 0, None
    while True:
        k += 1
        t_phase = k * per
        if t_phase > max_s:
            return {"mode": mode, "refused_at_s": None}
        commit = mode == "unit_level" or (attestor_at is None or t_phase < attestor_at)
        code = send("trip-2", k, base, start + t_phase, commit)
        if code is not None:
            return {"mode": mode, "code": code, "refused_at_s": round(t_phase, 3), "voucher": k,
                    "last_committed_at_s": last_commit_t, "segments_per_s": round(seg_s, 4)}
        if commit:
            last_commit_t = round(t_phase, 3)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--attestor-refuses-at", type=float, default=8.98,
                    help="phase seconds of the attestor's first meter_mismatch (dry run: 8.977 s)")
    ap.add_argument("--json-out", type=Path, default=None)
    a = ap.parse_args(argv)
    p = get_profile("toll_scaled")
    cap = p.max_units_per_second * p.burst_capacity_s
    out = {"profile": p.id, "limit_seg_per_s": p.max_units_per_second, "bucket_cap_segments": cap,
           "attestor_refuses_at_s": a.attestor_refuses_at, "cases": []}
    for idle, name in ((41.0, "full_bucket"), (None, "fresh")):
        for mode in ("unit_level", "full_stack"):
            if idle is None:
                r = run_fresh(mode, attestor_at=a.attestor_refuses_at)
            else:
                r = run(mode, factor=160 / 90, idle=idle, attestor_at=a.attestor_refuses_at)
            out["cases"].append({"case": name, **r})
            print(f"  {name:12} {mode:11} -> {r}")
    if a.json_out:
        a.json_out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return 0


def run_fresh(mode: str, *, attestor_at: float | None, max_s: float = 400.0) -> dict:
    """160 km/h from the first segment on a fresh channel (bucket starts at slack_s = 5 s)."""
    p = get_profile("toll_scaled")
    pol = ServicePolicy(p, paid_of=lambda ch: 0)
    seg_s = 90.0 / 3.6 / p.simulator.segment_m * (160 / 90)
    nonce, k, last = 0, 0, None
    while True:
        k += 1
        t = k / seg_s
        if t > max_s:
            return {"mode": mode, "refused_at_s": None}
        commit = mode == "unit_level" or t < attestor_at
        fields = {"sessionId": "trip-1", "cumulativeUnits": k, "timestamp": int(T0 + t), "segmentId": k}
        v = SimpleNamespace(channel=CHANNEL, nonce=nonce + 1, cumulativeAmount=p.amount(k),
                            serviceRef=p.service_ref(fields))
        try:
            pol.admit(v, fields, p.id, G0 + t + LAT, commit=commit)
        except PolicyRejected as exc:
            return {"mode": mode, "code": exc.code, "refused_at_s": round(t, 3), "voucher": k,
                    "last_committed_at_s": last, "segments_per_s": round(seg_s, 4)}
        if commit:
            nonce, last = nonce + 1, round(t, 3)


if __name__ == "__main__":
    raise SystemExit(main())
