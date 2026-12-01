"""E4 over-report sweep (v3): which layer rejects an over-report of a given size?

    python experiments/e4_sweep.py --local [--sizes 0.5,1,2,5,8,15,30,100] [--reps 5]
    ./venv/bin/python experiments/e4_sweep.py --live --sizes 2,8,30 --reps 3     # on the Pi

For each size s (% above the device's own meter reading) and position (early = the
3rd voucher of a session, late = the 50th), honest held vouchers are sent up to the
position, then ONE device-signed voucher claiming (1 + s/100) x the meter reading.
Recorded: which layer refused it — gateway (`implausible_rate`, F2 token bucket),
merchant (`meter_mismatch`, F3 meter) — or none (accepted: the documented residual).

--local  The real gateway relayer, merchant logic, device agent and meter, in ONE
         process on a SIMULATED clock (2 s ticks, 50 ms request latency), no chain
         (`paid` = 0 on a fresh channel per trial). Deterministic and fast.
--live   On the Pi, against the gateway in GATEWAY_URL (TLS, real merchant service),
         real time, `--live-dt` seconds between vouchers, ONE channel (CHANNEL_ADDRESS)
         with a new session per trial. Hold path only: no transaction is ever sent.

Output: experiments/results/e4_<mode>_<utc>.csv (or --out), one row per trial.
"""

from __future__ import annotations

import argparse
import csv
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (REPO_ROOT, REPO_ROOT / "device", REPO_ROOT / "shared"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

POSITIONS = {"early": 3, "late": 50}
FIELDS = ["mode", "size_pct", "position", "position_n", "rep", "meter_units", "claimed_units", "overclaim_units",
          "outcome", "layer", "reason", "rtt_ms", "profile", "utc"]
LAYER = {"implausible_rate": "gateway", "budget_exceeded": "gateway", "meter_mismatch": "merchant", "accepted": "none"}


def _forged(agent: Any, meter_event: Any, profile: Any, size_pct: float, chain_id: int, contract: str):
    """A device-signed held voucher claiming (1 + size%) x the meter's cumulative reading."""
    from eth_account.messages import encode_typed_data
    from voucher import Voucher

    units = int(meter_event.cumulative_mwh * (1 + size_pct / 100.0))
    fields = {"sessionId": meter_event.session_id, "cumulativeUnits": units, "timestamp": meter_event.timestamp}
    v = Voucher(channel=agent.config.channel, nonce=agent.nonce + 1,
                cumulativeAmount=agent.settled_baseline + profile.amount(units),
                serviceRef=profile.service_ref(fields), deadline=int(time.time()) + 3600)
    sig = agent.account.sign_message(encode_typed_data(full_message=v.to_typed_data(
        chain_id=chain_id, verifying_contract=contract))).signature
    agent.nonce += 1  # the nonce is spent whether or not the voucher is accepted
    return v, bytes(sig), fields, units


# --- local: everything in-process on a simulated clock ----------------------------------------


class _Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def run_local(sizes: list[float], positions: list[str], reps: int, profile_id: str) -> list[dict[str, Any]]:
    from eth_account import Account

    from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for
    from gateway.policy import PolicyRejected
    from gateway.relayer import Relayer, RelayerConfig, VoucherRejected
    from merchant.service import CountersignRequest, Merchant, MerchantConfig, MerchantRefused
    from profiles import get_profile

    profile = get_profile(profile_id)
    chain_id, contract = 84532, "0x00000000000000000000000000000000000000cD"
    rows: list[dict[str, Any]] = []
    for size in sizes:
        for pos in positions:
            for rep in range(reps):
                device, gateway, mkey = Account.create(), Account.create(), Account.create()
                channel = Account.create().address  # a fresh channel per trial
                clock = _Clock(1_800_000_000.0)
                merchant = Merchant(MerchantConfig(private_key=mkey.key.hex(), payout=Account.create().address,
                                                   chain_id=chain_id, verifying_contract=contract,
                                                   profile_id=profile_id, allowed=["127.0.0.1"], gain_seed=rep),
                                    clock=clock)

                class _InProc:
                    tls = "inproc"

                    def countersign(self, voucher, service, prof, t0):
                        body = {"voucher": {"channel": voucher.channel, "nonce": voucher.nonce,
                                            "cumulativeAmount": int(voucher.cumulativeAmount),
                                            "serviceRef": "0x" + bytes(voucher.serviceRef).hex(),
                                            "deadline": voucher.deadline},
                                "profile": prof, "service": service, "t0": t0}
                        try:
                            out = merchant.countersign(CountersignRequest(**body))
                        except MerchantRefused as exc:
                            raise PolicyRejected(exc.code, exc.reason) from exc
                        return bytes.fromhex(out["sigMerchant"][2:]), {"location": "inproc"}, 0.0

                relayer = Relayer(config=RelayerConfig(chain_id=chain_id, payment_channel=contract,
                                                       gateway_private_key=gateway.key.hex(),
                                                       device_address=device.address, merchant_address=merchant.address,
                                                       policy=True, service_profile=profile_id, receipts=False))
                relayer.policy._paid_of = lambda ch: 0
                relayer.merchant = _InProc()
                config = AgentConfig(channel=channel, verifying_contract=contract, chain_id=chain_id, profile=profile)
                agent = DeviceAgent(account=device, config=config, transport=LoggingTransport(stream=None))
                meter = meter_for(config, power_kw=profile.simulator.power_kw,
                                  tick_seconds=profile.simulator.tick_seconds, seed=rep)
                meter.time_fn = clock
                meter.start_session(f"e4-{size}-{pos}-{rep}")

                def send(v, sig, fields):
                    clock.t += 0.05  # request latency: the gateway and merchant see it a bit later
                    relayer.relay(v, sig, service=fields, profile=profile_id, hold=True, t0=clock.t - 0.05,
                                  t2=clock.t)

                outcome, reason = "accepted", None
                for _ in range(POSITIONS[pos] - 1):
                    clock.t += profile.simulator.tick_seconds - 0.05
                    signed = agent.handle_event(meter.tick())
                    send(signed.voucher, signed.signature, {"sessionId": signed.event.session_id,
                                                            "cumulativeUnits": signed.event.cumulative_mwh,
                                                            "timestamp": signed.event.timestamp})
                clock.t += profile.simulator.tick_seconds - 0.05
                ev = meter.tick()
                v, sig, fields, units = _forged(agent, ev, profile, size, chain_id, contract)
                try:
                    send(v, sig, fields)
                except PolicyRejected as exc:
                    outcome, reason = exc.code, exc.reason
                except VoucherRejected as exc:
                    outcome, reason = "rejected_other", exc.reason
                rows.append(_row("local", size, pos, rep, ev.cumulative_mwh, units, outcome, reason, None, profile_id))
    return rows


# --- live: on the Pi, real gateway + merchant, hold path only ---------------------------------


def run_live(sizes: list[float], positions: list[str], reps: int, dt: float) -> list[dict[str, Any]]:
    import os

    from agent import AgentConfig, DeviceAgent, load_account, meter_for
    from receipt import check_pinned_against_channel, pinned_gateway
    from run_tick import load_env
    from transport.http_client import GatewayError, transport_from_env

    env = load_env()
    env = {**env, **{k: v for k, v in os.environ.items() if k in env or k.startswith(("GATEWAY_", "DEVICE_"))}}
    config = AgentConfig.from_env()
    profile = config.profile
    t = transport_from_env(env)
    state = t.channel_state(config.channel)
    check_pinned_against_channel(pinned_gateway(env), state)
    agent = DeviceAgent(account=load_account(), config=config, transport=t)
    agent.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    meter = meter_for(config, power_kw=profile.simulator.power_kw, tick_seconds=profile.simulator.tick_seconds,
                      seed=secrets.randbelow(2**31))
    rows: list[dict[str, Any]] = []
    for size in sizes:
        for pos in positions:
            for rep in range(reps):
                # A new session per trial; the nonce keeps counting (the gateway and the merchant
                # remember every accepted one), the amount restarts from what the chain paid.
                # Sessions on one charger do not overlap: the merchant starts a new session's window
                # no earlier than its last countersign (F3 #15), while the device meter credits a
                # session's first tick with a nominal tick of energy. Back-to-back sessions closer
                # than one tick would make an HONEST first voucher look over-reported, so wait.
                time.sleep(profile.simulator.tick_seconds + 1.0)
                meter.start_session()
                agent.cumulative_amount = agent.settled_baseline
                outcome, reason, rtt = "accepted", None, None
                try:
                    for _ in range(POSITIONS[pos] - 1):
                        time.sleep(dt)
                        signed = agent.handle_event(meter.tick())
                        try:
                            t.send(signed, hold=True)
                        except GatewayError as exc:
                            # Held vouchers advance the gateway's/merchant's nonce but not the chain's,
                            # so a re-run on the same channel resumes too low: adopt the gateway's last
                            # accepted nonce once and re-sign this tick with the next one.
                            import re

                            m = re.search(r"stale_nonce: nonce \d+ <= accepted (\d+)", str(exc))
                            if not m:
                                raise
                            agent.nonce = int(m.group(1))
                            agent.cumulative_amount = agent.settled_baseline
                            signed.voucher = agent.build_voucher(signed.event)
                            signed.signature = agent.sign_voucher(signed.voucher)
                            agent.nonce, agent.cumulative_amount = signed.voucher.nonce, signed.voucher.cumulativeAmount
                            t.send(signed, hold=True)
                    time.sleep(dt)
                    ev = meter.tick()
                    v, sig, fields, units = _forged(agent, ev, profile, size, config.chain_id, config.verifying_contract)
                    body = {"voucher": {"channel": v.channel, "nonce": v.nonce, "cumulativeAmount": str(v.cumulativeAmount),
                                        "serviceRef": "0x" + v.serviceRef.hex(), "deadline": v.deadline},
                            "sigDevice": "0x" + sig.hex(), "profile": profile.id, "service": fields, "hold": True,
                            "t0": ev.t0_ns / 1e9, "t1": time.time()}
                    started = time.perf_counter()
                    r = t.session.post(f"{t.url}/voucher", json=body, timeout=30)
                    rtt = round((time.perf_counter() - started) * 1000, 3)
                    if r.status_code != 200:
                        payload = r.json()
                        outcome, reason = payload.get("code") or f"http_{r.status_code}", payload.get("reason")
                except GatewayError as exc:  # an HONEST voucher was refused: record it, it matters
                    outcome, reason, units, ev = "honest_refused", str(exc), 0, meter.tick()
                rows.append(_row("live", size, pos, rep, ev.cumulative_mwh, units, outcome, reason, rtt, profile.id))
                print(f"  {size:>5}% {pos:<5} rep {rep}: {outcome}", file=sys.stderr, flush=True)
    return rows


def _row(mode, size, pos, rep, meter_units, claimed, outcome, reason, rtt, profile_id) -> dict[str, Any]:
    return {"mode": mode, "size_pct": size, "position": pos, "position_n": POSITIONS[pos], "rep": rep,
            "meter_units": meter_units, "claimed_units": claimed, "overclaim_units": claimed - meter_units,
            "outcome": outcome, "layer": LAYER.get(outcome, "other"), "reason": (reason or "")[:200],
            "rtt_ms": rtt, "profile": profile_id, "utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E4 over-report sweep (v3).")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--local", action="store_true")
    mode.add_argument("--live", action="store_true")
    ap.add_argument("--sizes", default="0.5,1,2,5,8,15,30,100")
    ap.add_argument("--positions", default="early,late")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--profile", default="ev_charging_scaled", help="--local only (live uses the device's)")
    ap.add_argument("--live-dt", type=float, default=0.5, help="seconds between live vouchers")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    sizes = [float(s) for s in args.sizes.split(",")]
    positions = args.positions.split(",")
    rows = (run_local(sizes, positions, args.reps, args.profile) if args.local
            else run_live(sizes, positions, args.reps, args.live_dt))
    out = args.out or REPO_ROOT / "experiments" / "results" / (
        f"e4_{'local' if args.local else 'live'}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} trials -> {out}")
    table: dict[tuple, dict[str, int]] = {}
    for r in rows:
        table.setdefault((r["size_pct"], r["position"]), {}).setdefault(r["layer"], 0)
        table[(r["size_pct"], r["position"])][r["layer"]] += 1
    for (size, pos), layers in sorted(table.items()):
        print(f"  +{size:>5}%  {pos:<5}  " + "  ".join(f"{k}={v}" for k, v in sorted(layers.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
