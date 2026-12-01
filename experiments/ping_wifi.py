"""Direct WiFi wake-up check, results-v1 method: PC -> Pi pings over wlan0, one every 3 s.

    python experiments/ping_wifi.py --setting on|off [--n 10] [--gap 3] [--host 192.168.32.65] --out FILE

Appends rows (utc, setting, wifiPowersave as read from the Pi, seq, rtt_ms or blank on loss) to a CSV.
The 3 s gap is the idle pattern the E2 runner produces; a dozing radio shows as ~100-500 ms replies
(docs/measurements.md, "M5 controlled config", 2026-10-14: 4/10 at 447-507 ms with power save on).
"""

from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from experiments.runner import ssh  # noqa: E402


def one_ping(host: str) -> float | None:
    if sys.platform == "win32":
        out = subprocess.run(["ping", "-n", "1", "-w", "2000", host], capture_output=True, text=True).stdout
        m = re.search(r"time[=<]\s*(\d+)\s*ms", out)
    else:
        out = subprocess.run(["ping", "-c", "1", "-W", "2", host], capture_output=True, text=True).stdout
        m = re.search(r"time=([\d.]+)\s*ms", out)
    return float(m.group(1)) if m else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setting", choices=["on", "off"], required=True)
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--gap", type=float, default=3.0)
    ap.add_argument("--host", default="192.168.32.65")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    ps = ssh('nmcli -g 802-11-wireless.powersave connection show "$(nmcli -g GENERAL.CONNECTION device show wlan0)"').strip()
    want = {"on": {"enable", "3"}, "off": {"disable", "2"}}[a.setting]
    if ps not in want:
        raise SystemExit(f"Pi power saving is {ps!r}, expected {sorted(want)}")
    new = not a.out.exists()
    with a.out.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["utc", "setting", "wifiPowersave", "seq", "rtt_ms"])
        for i in range(1, a.n + 1):
            time.sleep(a.gap)
            rtt = one_ping(a.host)
            w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), a.setting, ps, i,
                        "" if rtt is None else rtt])
            print(f"  {a.setting} {i:2d}: {rtt if rtt is not None else 'lost'} ms", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
