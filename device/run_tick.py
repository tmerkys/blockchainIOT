"""M2 device leg: one service tick, originating on the Pi.

    ./venv/bin/python device/run_tick.py

CLAUDE.md's M2 is "done when the same flow runs with the sensor event
physically originating on the Pi". This is that command. It runs on the Pi,
holds the device key, and talks to a gateway on another machine; it deploys
nothing, funds nothing, and never sends a transaction.

**The clock.** This is what separates M2's instrumentation from M1's. In M1
every mark came off one machine, so `t4 - t0` was a subtraction of two
readings of the same clock. Here `t0` is the Pi's and the gateway's marks are
the laptop's, and subtracting across that boundary would silently fold the NTP
offset between the two boxes into the headline H1 number — in exactly the
direction nobody would notice, because a plausible latency stays plausible
after a few milliseconds of skew are added to it.

So the reported number never crosses the boundary. The gateway holds the HTTP
request open until it has the receipt, which means the reply landing on the Pi
*is* the Pi's own observation of "settled in a block". `HttpTransport` stamps
that instant (`t4_dev`) on the same monotonic clock `sensor.py` stamps `t0` on,
and

    reported latency = t4_dev - t0        both on the Pi, monotonic

has no clock-offset term in it at all. It is a slight over-measure of the
gateway's `t4` — it includes the reply's trip back down the wire — and that is
the right direction to be wrong in: it cannot flatter the result.

The gateway's own t2-t5 still come back and are still used, but only in
differences among themselves, which share the laptop's clock. The offset
between the two machines is estimated and printed as a diagnostic (CLAUDE.md
asks for it in `docs/measurements.md`); nothing is corrected by it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _path in (_HERE, _HERE.parent / "shared"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from eth_account import Account  # noqa: E402
from eth_account.messages import encode_typed_data  # noqa: E402

from agent import AgentConfig, DeviceAgent, load_account, meter_for  # noqa: E402
from transport.http_client import transport_from_env, DeviceMarks, GatewayError, HttpTransport  # noqa: E402
from voucher import Voucher  # noqa: E402

ENV_FILE = _HERE.parent / ".env"


def load_env(path: Path = ENV_FILE) -> dict[str, str]:
    """Read the Pi's `.env` into a dict and into `os.environ`.

    Same minimal `KEY=value` reader as `scripts/e2e_m1.py`, duplicated rather
    than imported: only `device/` and `shared/` are meant to survive onto the
    Pi, and a device script that imports from `scripts/` would quietly make
    the whole repo a deployment dependency.
    """
    if not path.exists():
        raise SystemExit(f"no {path} — copy .env.example and fill in the device section")

    values: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SystemExit(f"{path}:{lineno}: expected KEY=value, got {raw!r}")
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    # Real environment variables win, so a run can be overridden without an edit.
    for key, value in values.items():
        os.environ.setdefault(key, value)
    # ...in the returned dict too (smoke test v3-S3 finding): callers read GATEWAY_URL,
    # DEVICE_TLS_*, GATEWAY_ADDRESS from this dict, so returning the file's values made an
    # environment override of those silently ignored.
    # The whole environment view: file values were put into os.environ above without
    # overwriting, so this is "file, with real environment variables winning" — including
    # keys that exist ONLY in the environment (e.g. VERIFY_RECEIPTS, GATEWAY_PLAIN_HTTP from
    # an overlay), which a file-keys-only dict silently dropped (docs/ai_errors.md #22).
    return dict(os.environ)



def ms(ns: int | None) -> str:
    return "      -- " if ns is None else f"{ns / 1e6:8.1f} ms"


def gateway_ms(a: float | None, b: float | None) -> str:
    """Format a gateway-internal span. Both marks are the laptop's clock."""
    if a is None or b is None:
        return "      -- "
    return f"{(a - b) * 1000:8.1f} ms"


def report(result: dict[str, Any], signed: Any, marks: DeviceMarks) -> None:
    """Print the decomposition, keeping each span's clock explicit."""
    t2, t3, t4, t5, t6 = (result.get(k) for k in ("t2", "t3", "t4", "t5", "t6"))
    signing_ns = signed.signing_ns
    wall_ns = marks.t4_dev_mono_ns - signed.event.t0_mono_ns
    reported_ns = marks.reported_latency_ns(signed.event.t0_mono_ns, t4, t6)

    print("\n--- device clock (Pi, monotonic) ---------------------------------")
    print(f"  signing          t1 - t0       {ms(signing_ns)}")
    print(f"  round trip       t4_dev - send {ms(marks.rtt_ns)}")
    print(f"  reply wait       t4_dev - t0   {ms(wall_ns)}   (includes the confirm wait)")
    print(f"  REPORTED         t4  - t0      {ms(reported_ns)}   <- the H1 number")
    print("    = reply wait - the gateway's post-receipt hold (t6 - t4). CLAUDE.md")
    print("      scores confirmation depth as t5 - t4 and keeps it out of t4 - t0.")

    print("\n--- gateway clock (laptop, internal spans only) -------------------")
    print(f"  build + broadcast  t3 - t2     {gateway_ms(t3, t2)}")
    print(f"  inclusion          t4 - t3     {gateway_ms(t4, t3)}")
    print(f"  confirmation       t5 - t4     {gateway_ms(t5, t4)}")
    print(f"  post-receipt hold  t6 - t4     {ms(marks.post_receipt_ns(t4, t6))}")
    print(f"  gateway occupancy  t6 - t2     {gateway_ms(t6, t2)}")

    print("\n--- derived (no clock-offset term) -------------------------------")
    network_ns = marks.network_ns(t2, t6)
    print(f"  network + framing, both legs   {ms(network_ns)}")
    print("    = device round trip - gateway occupancy; each span is one clock,")
    print("      so the two machines' offsets cancel instead of accumulating.")

    print("\n--- clock skew check (diagnostic only) ---------------------------")
    offset_ns = marks.clock_offset_ns(t2, t6)
    if offset_ns is None:
        print("  gateway did not return t2/t6 — cannot estimate the offset")
    else:
        print(f"  estimated offset, gateway - device  {offset_ns / 1e6:+.1f} ms")
        print("  Not subtracted from anything above. Log it in docs/measurements.md.")

    print("\n--- cost ---------------------------------------------------------")
    gas_used = result.get("gasUsed")
    price = result.get("effectiveGasPrice")
    l1_fee, l1_gas, l1_price = (result.get(k) for k in ("l1Fee", "l1GasUsed", "l1GasPrice"))

    print(f"  gasUsed             {gas_used:,}" if gas_used else "  gasUsed             --")
    print(f"  effectiveGasPrice   {price:,} wei" if price else "  effectiveGasPrice   --")
    l2_fee = gas_used * price if gas_used and price else None
    if l2_fee is not None:
        print(f"  L2 execution fee    {l2_fee:,} wei")

    if l1_fee is None:
        print("  l1Fee               n/a (not an OP-stack chain)")
    else:
        # On Base this is often the larger half of the bill. Reporting the L2
        # fee alone is the understatement CLAUDE.md warns about, so the total
        # is spelled out here rather than left to be added up later.
        print(f"  l1Fee (data avail.) {l1_fee:,} wei")
        if l1_gas is not None and l1_price is not None:
            print(f"    from              {l1_gas:,} L1 gas @ {l1_price:,} wei")
        if l2_fee is not None:
            total = l2_fee + l1_fee
            share = 100 * l1_fee / total if total else 0
            print(f"  TOTAL fee           {total:,} wei  ({share:.0f}% of it L1 data)")
    print("  Gas units are the reproducible figure; EUR only against one pinned")
    print("  ETH price on one stated date (CLAUDE.md, Instrumentation).")

    print("\n--- settlement ---------------------------------------------------")
    print(f"  tx               {result.get('txHash')}")
    print(f"  block            {result.get('blockNumber')}")
    print(f"  channel          {result.get('channel')}")
    print(f"  nonce            {result.get('nonce')}")
    print(f"  cumulativeAmount {int(result['cumulativeAmount']):,} wei")
    # The chain's view of the service fact, against what this Pi hashed and signed.
    expected = "0x" + signed.voucher.serviceRef.hex()
    verdict = "matches the voucher this Pi signed" if result.get("serviceRef") == expected else "MISMATCH"
    print(f"  serviceRef       {result.get('serviceRef')}")
    print(f"  serviceRef check {verdict}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One device tick, from the Pi (M2).")
    parser.add_argument("--power-kw", type=float, default=None,
                        help="nominal charger power (default: the service profile's)")
    parser.add_argument("--tick-seconds", type=float, default=None,
                        help="metering interval (default: the service profile's)")
    parser.add_argument("--seed", type=int, default=None, help="meter seed, for a repeatable run")
    parser.add_argument("--session", default=None, help="reuse a session id across runs")
    args = parser.parse_args(argv)

    env = load_env()
    gateway_url = env.get("GATEWAY_URL")
    if not gateway_url:
        raise SystemExit(f"{ENV_FILE} is missing GATEWAY_URL (e.g. http://192.168.32.54:8000)")

    config = AgentConfig.from_env()
    # The key is only ever read here, from the keystore this Pi generated.
    account = load_account()

    print("=== 1. device ====================================================")
    print(f"  address          {account.address}")
    print(f"  keystore         {env.get('DEVICE_KEYSTORE', '(raw key from .env)')}")
    print(f"  channel          {config.channel}")
    print(f"  verifyingContract {config.verifying_contract}  chainId {config.chain_id}")

    print("  merchant         countersigns at its own service, asked by the gateway (v3 F3)")

    print("\n=== 2. gateway ===================================================")
    transport = transport_from_env(env)  # v3 F4: TLS unless ALLOW_PLAINTEXT_HTTP=1
    print(f"  tls              {transport.tls}  {transport.tls_handshake or ''}")
    try:
        health = transport.health()
    except GatewayError as exc:
        raise SystemExit(f"  {exc}\n  Is uvicorn bound to 0.0.0.0 and the port open on the laptop?")
    print(f"  url              {gateway_url}")
    print(
        f"  health           status={health['status']} chainIdMatches={health['chainIdMatches']} "
        f"contractDeployed={health['contractDeployed']} submit={health['submit']}"
    )
    if health.get("device") and health["device"] != account.address:
        # The gateway would reject the voucher anyway; saying so now is clearer
        # than a 422 that looks like a signing bug.
        raise SystemExit(
            f"  gateway expects device {health['device']}, this Pi is {account.address}\n"
            "  Re-run scripts/m2_setup.py on the laptop with this Pi's address."
        )

    state = transport.channel_state(config.channel)
    if not state.get("exists"):
        raise SystemExit(
            f"  channel {config.channel} does not exist on chain {config.chain_id}.\n"
            "  Re-run scripts/m2_setup.py on the laptop."
        )
    if state["device"] != account.address:
        raise SystemExit(
            f"  channel's device is {state['device']}, this Pi is {account.address}"
        )
    from receipt import check_pinned_against_channel, pinned_gateway, verify_receipt

    pinned = pinned_gateway(env)  # v3 F5: the gateway address the device trusts
    check_pinned_against_channel(pinned, state)
    print(
        f"  channel state    paid {int(state['paid']):,} wei, nonce {state['nonce']}, "
        f"deposit {int(state['deposit']):,} wei"
    )

    print("\n=== 3. one tick ==================================================")
    agent = DeviceAgent(account=account, config=config, transport=transport)
    # Resume from what the chain has already settled, so this voucher is
    # monotonic even though the meter session restarts at zero.
    agent.resume_from(paid=int(state["paid"]), nonce=int(state["nonce"]))
    meter = meter_for(config, power_kw=args.power_kw, tick_seconds=args.tick_seconds, seed=args.seed)
    session = meter.start_session(args.session)

    event = meter.tick()
    signed = agent.handle_event(event)
    print(f"  session          {session}")
    print(
        f"  tick {event.sequence}: {event.cumulative_kwh:.6f} kWh cumulative, "
        f"nonce {signed.voucher.nonce}, {signed.voucher.cumulativeAmount:,} wei owed"
    )

    try:
        result = transport.send(signed)
    except GatewayError as exc:
        print(f"\n  GATEWAY REFUSED: {exc}")
        if exc.body:
            print(f"  body: {json.dumps(exc.body, indent=2)}")
        return 1

    if not result.get("submitted"):
        print(f"\n  accepted but not submitted: {result.get('reason')}")
        return 1

    rc = verify_receipt(result, signed.voucher, gateway=pinned, chain_id=config.chain_id,
                        verifying_contract=config.verifying_contract)
    print("\n=== 4. results ===================================================")
    assert transport.last_marks is not None  # send() returned, so it stamped
    report(result, signed, transport.last_marks)
    print(f"  signed receipt   {rc.status} ({rc.ms:.3f} ms){'  ' + rc.reason if rc.reason else ''}")
    return 0 if rc.ok else 2  # v3 F5: unconfirmed tick


if __name__ == "__main__":
    raise SystemExit(main())
