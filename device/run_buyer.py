"""v3.1 G4: the sensor_data buyer on the Pi (device role, seller-first), one JSON line per reading.

    ./venv/bin/python device/run_buyer.py --n 3 --gap-min 2 --gap-max 4 --expect-iface wlan0   # P1: settle each
    ./venv/bin/python device/run_buyer.py --n 50 --hold --close-at-end                         # P2: channel mode
    ./venv/bin/python device/run_buyer.py --n 40 --hold --gap-min 0.5 --gap-max 0.5 --stop-on-refusal  # P3

Same data channel as `device/run_batch.py` (its `build_record`, so the P1 CSV has the same
columns for every profile), plus the G2 timing fields (author, G2):
  offer_ms              offer round trip (buyer -> gateway -> sensor -> back), monotonic
  t_reading_verify_ms   the buyer's checks before signing, signing excluded
  latency_ms            t4 - t0 with t0 = the OFFER REQUEST (the buyer's service event)
  latency_from_post_ms  t4 - t_send with t_send = the voucher POST: the path segment that is
                        comparable with ev_charging's latency_ms
  sensor_fault          what the sensor's offer says about its fault mode (D2 instance only)
`signing_ms` is the buyer's countersignature (its only signing work). A reading the buyer
refuses (bad sensor signature, count mismatch, ...) is a row with status `buyer_refused` and
the buyer's code in `reject_code`: nothing was signed or sent.

Env: as run_batch (GATEWAY_URL, CHANNEL_ADDRESS, VERIFYING_CONTRACT, CHAIN_ID, SERVICE_PROFILE,
the device key) plus SENSOR_ADDRESS, the sensor this buyer trusts (pinned, never taken from a
response).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parent / "shared"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from agent import AgentConfig, load_account  # noqa: E402
from buyer import BuyerRefused, SensorBuyer  # noqa: E402
from run_batch import (  # noqa: E402
    LOG_DIR, STATUS_ERROR, STATUS_OK, STATUS_REFUSED, STATUS_UNREACHABLE, STATUS_WRONG_IFACE, ReceiptGuard,
    build_record, classify, reject_code_of, route_iface,
)
from run_tick import load_env  # noqa: E402
from transport.http_client import GatewayError, transport_from_env  # noqa: E402
from voucher import Voucher  # noqa: E402

STATUS_BUYER_REFUSED = "buyer_refused"
STATUS_HELD = "held"


def say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="sensor_data buyer (v3.1 G4).")
    ap.add_argument("--n", type=int, required=True, help="readings to buy")
    ap.add_argument("--gap-min", type=float, default=2.0)
    ap.add_argument("--gap-max", type=float, default=4.0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--expect-iface", default=None)
    ap.add_argument("--timeout", type=float, default=150.0)
    ap.add_argument("--hold", action="store_true", help="channel mode: every reading on the hold path")
    ap.add_argument("--close-at-end", action="store_true", help="with --hold: close() with the last held voucher")
    ap.add_argument("--stop-on-refusal", action="store_true", help="P3: stop at the first refusal (any layer)")
    ap.add_argument("--max-seconds", type=float, default=None, help="stop after this long")
    ap.add_argument("--max-consecutive-failures", type=int, default=5)
    ap.add_argument("--tag", default="buyer")
    a = ap.parse_args(argv)

    env = load_env()
    gateway_host = urlparse(env["GATEWAY_URL"]).hostname or ""
    config = AgentConfig.from_env()
    sensor = env.get("SENSOR_ADDRESS", "").strip()
    if not sensor:
        raise SystemExit("SENSOR_ADDRESS (the sensor this buyer trusts) is not set")
    account = load_account()
    transport = transport_from_env(env, timeout=a.timeout)
    state = transport.channel_state(config.channel)  # opens the keep-alive connection, primes `paid`
    if not state.get("exists") or state.get("closed"):
        raise SystemExit(f"channel {config.channel} is missing or closed")
    guard = ReceiptGuard(env, config, state)
    buyer = SensorBuyer(account=account, config=config, sensor_address=sensor)
    buyer.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    session = buyer.start_session()
    rng = random.Random(a.seed)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    backup = (LOG_DIR / f"{a.tag}.jsonl").open("a", encoding="utf-8")
    say(f"buyer {a.tag}: {a.n} readings, channel {config.channel}, session {session}, "
        f"{'hold' if a.hold else 'settle each'}, nonce from {state['nonce']}")
    started = time.monotonic()
    failures, last_body = 0, None
    for run in range(1, a.n + 1):
        if run > 1:
            time.sleep(rng.uniform(a.gap_min, a.gap_max))
        if a.max_seconds is not None and time.monotonic() - started > a.max_seconds:
            say(f"  stopping: --max-seconds {a.max_seconds} reached")
            break
        iface = route_iface(gateway_host)
        signed = marks = result = rc = reject_code = None
        error, extra = None, {"offer_ms": None, "t_reading_verify_ms": None, "latency_from_post_ms": None,
                              "sensor_fault": None, "t_rel_s": round(time.monotonic() - started, 3), "session": session}
        cpu: dict[str, int | None] = {}
        if a.expect_iface and iface != a.expect_iface:
            status, error = STATUS_WRONG_IFACE, f"route to {gateway_host} leaves by {iface}, expected {a.expect_iface}"
        else:
            c0 = time.process_time_ns()
            t0_ns, t0_mono = time.time_ns(), time.monotonic_ns()
            try:
                offer = transport.request_offer(buyer.offer_request())
                m1 = time.monotonic_ns()
                extra["offer_ms"] = round((m1 - t0_mono) / 1e6, 3)
                extra["sensor_fault"] = offer.get("sensorFault")
                v = buyer.verify(offer)
                m2 = time.monotonic_ns()
                extra["t_reading_verify_ms"] = round((m2 - m1) / 1e6, 3)
                body = buyer.countersign(offer, hold=a.hold, verified=v)
                t1_ns, m3 = time.time_ns(), time.monotonic_ns()
                body["t0"], body["t1"] = t0_ns / 1e9, t1_ns / 1e9
                cpu["sign"] = time.process_time_ns() - c0
                ov = offer["voucher"]
                voucher = Voucher(channel=ov["channel"], nonce=int(ov["nonce"]),
                                  cumulativeAmount=int(ov["cumulativeAmount"]), serviceRef=ov["serviceRef"],
                                  deadline=int(ov["deadline"]))
                signed = SimpleNamespace(voucher=voucher, t1_ns=t1_ns, signing_ns=m3 - m2,
                                         event=SimpleNamespace(t0_ns=t0_ns, t0_mono_ns=t0_mono))
                last_body = body
                result = transport.send_body(body)
                status = STATUS_HELD if a.hold and result.get("held") else classify(result)
                status, rc = guard.check(result, signed, status if status != STATUS_HELD else STATUS_OK)
                if a.hold and status == STATUS_OK:
                    status = STATUS_HELD
            except BuyerRefused as exc:
                status, error, reject_code = STATUS_BUYER_REFUSED, exc.reason, exc.code
            except GatewayError as exc:
                status = STATUS_REFUSED if exc.status else STATUS_UNREACHABLE
                error, reject_code = str(exc), reject_code_of(exc)
            except Exception as exc:  # noqa: BLE001 - a row, not a crash
                status, error = STATUS_ERROR, f"{type(exc).__name__}: {exc}"
            cpu["device"] = time.process_time_ns() - c0
            marks = transport.last_marks if signed is not None else None
            if marks is not None and signed is not None and marks.t_send_ns < signed.t1_ns:
                marks = None
            if marks is not None and result is not None and status == STATUS_OK:
                lp = marks.reported_latency_ns(marks.t_send_mono_ns, result.get("t4"), result.get("t6"))
                extra["latency_from_post_ms"] = round(lp / 1e6, 3) if lp is not None else None
        record = build_record(run=run, iface=iface, signed=signed, marks=marks, result=result, status=status,
                              error=error, cpu=cpu, profile=config.profile_id, tls=transport.tls,
                              tls_handshake_ms=(transport.tls_handshake or {}).get("tlsMs") if run == 1 else None,
                              receipt=rc, reject_code=reject_code)
        record.update(extra)
        line = json.dumps(record, separators=(",", ":"))
        print(line, flush=True)
        backup.write(line + "\n")
        backup.flush()
        lat = record["latency_ms"]
        say(f"  reading {run:>3}/{a.n}  {status:<14} " + (f"{lat:8.1f} ms" if lat is not None else (reject_code or error or "")))
        ok = status in (STATUS_OK, STATUS_HELD)
        if not ok and a.stop_on_refusal:
            break
        failures = 0 if ok else failures + 1
        if failures >= a.max_consecutive_failures:
            say(f"aborting: {failures} consecutive failures")
            return 2

    if a.close_at_end and a.hold and last_body is not None:
        body = {k: v for k, v in last_body.items() if k != "hold"}
        body["close"] = True
        rec: dict[str, Any] = {"kind": "close", "nonce": body["voucher"]["nonce"],
                               "cumulativeAmount": str(body["voucher"]["cumulativeAmount"]), "profile": config.profile_id}
        try:
            r = transport.send_body(body)
            rec.update({"status": "closed" if r.get("closed") else "close_not_closed", "txHash": r.get("txHash"),
                        "gasUsed": r.get("gasUsed"), "l1Fee": r.get("l1Fee"),
                        "effectiveGasPrice": r.get("effectiveGasPrice"), "blockNumber": r.get("blockNumber"),
                        "rtt_ms": round(transport.last_rtt_ns / 1e6, 3) if transport.last_rtt_ns else None})
        except GatewayError as exc:
            rec.update({"status": "close_refused", "error": str(exc), "reject_code": reject_code_of(exc)})
        print(json.dumps(rec, separators=(",", ":")), flush=True)
        say(f"  close: {rec['status']} {rec.get('txHash') or rec.get('error', '')}")
    backup.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
