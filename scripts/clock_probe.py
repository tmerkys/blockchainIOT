"""Measure the PC-Pi clock offset directly (NTP-style, over one SSH session).

    python scripts/clock_probe.py [--host iotpay-pi] [--samples 50]

For each sample the PC writes a line, the Pi answers with its time.time_ns(), and the PC
records its send and receive times. offset = pi_time - midpoint(send, receive), i.e.
positive means the Pi's clock is ahead of the PC's. The minimum-RTT sample is the estimate;
the median of all samples is printed as a check. Prints one JSON line.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from datetime import datetime, timezone

PI_CMD = "python3 -u -c 'import sys,time; [print(time.time_ns(), flush=True) for _ in sys.stdin]'"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="iotpay-pi")
    ap.add_argument("--samples", type=int, default=50)
    args = ap.parse_args()

    p = subprocess.Popen(["ssh", args.host, PI_CMD],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    rows = []
    try:
        for i in range(args.samples + 3):
            a = time.time_ns()
            p.stdin.write("x\n")
            p.stdin.flush()
            pi = int(p.stdout.readline())
            b = time.time_ns()
            if i >= 3:  # warm-up
                rows.append(((b - a) / 1e6, (pi - (a + b) / 2) / 1e6))
            time.sleep(0.05)
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    best = min(rows)
    print(json.dumps({
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "samples": len(rows),
        "min_rtt_ms": round(best[0], 3),
        "pi_minus_pc_ms_at_min_rtt": round(best[1], 3),
        "pi_minus_pc_ms_median": round(statistics.median(o for _, o in rows), 3),
        "rtt_ms_median": round(statistics.median(r for r, _ in rows), 3),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
