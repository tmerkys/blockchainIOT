"""Run the invariant campaign and its coverage check, and optionally save a result file.

    python scripts/invariant_run.py                      # fast profile (default)
    python scripts/invariant_run.py --profile paper --out experiments/results/invariant_paper_<date>.txt

Steps: clear contracts/cache/invariant/stats.jsonl, run
`forge test --match-path 'test/invariant/*' -vv` under FOUNDRY_PROFILE, then
scripts/invariant_coverage_check.py on the stats it wrote. With --out, the file gets a
header (UTC date, commit, working-tree state, forge version, profile, seed, runs,
depth, OS, CPU, wall time), the forge output and the coverage report.

Exit code: 0 only if forge passed AND the coverage check passed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
STATS = CONTRACTS / "cache" / "invariant" / "stats.jsonl"

sys.path.insert(0, str(ROOT / "scripts"))
from invariant_coverage_check import check  # noqa: E402


def _run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, errors="replace").stdout.strip()


def cpu_name() -> str:
    if sys.platform == "win32":
        name = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        if name:
            return name
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        m = re.search(r"model name\s*:\s*(.+)", cpuinfo.read_text())
        if m:
            return m.group(1).strip()
    return platform.processor() or "unknown"


def profile_settings(profile: str) -> dict[str, str]:
    env = dict(os.environ, FOUNDRY_PROFILE=profile)
    cfg = _run(["forge", "config"], cwd=CONTRACTS, env=env)
    out = {"runs": "?", "depth": "?", "dictionary_weight": "?", "seed": "none (random)"}
    section = None
    for line in cfg.splitlines():
        s = line.strip()
        if s.startswith("["):
            section = s
            continue
        if section == "[invariant]":
            m = re.match(r"(runs|depth|dictionary_weight)\s*=\s*(\d+)", s)
            if m:
                out[m.group(1)] = m.group(2)
        if section == "[fuzz]":
            m = re.match(r"seed\s*=\s*\"?([0-9a-fA-Fx]+)\"?", s)
            if m:
                out["seed"] = m.group(1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", default="default", help="foundry profile: default (fast) or paper")
    ap.add_argument("--out", type=Path, default=None, help="write header + forge output + coverage here")
    ap.add_argument("--keep-stats", type=Path, default=None, help="copy the per-run stats.jsonl here")
    args = ap.parse_args()

    if STATS.exists():
        STATS.unlink()
    env = dict(os.environ, FOUNDRY_PROFILE=args.profile)
    settings = profile_settings(args.profile)

    started = dt.datetime.now(dt.timezone.utc)
    t0 = time.monotonic()
    proc = subprocess.run(
        ["forge", "test", "--match-path", "test/invariant/*", "-vv"],
        cwd=CONTRACTS, env=env, capture_output=True, text=True, errors="replace",
    )
    wall = time.monotonic() - t0
    forge_out = proc.stdout + (("\n" + proc.stderr) if proc.stderr.strip() else "")
    # drop solc lint notes, they are not part of the result
    forge_out = "\n".join(
        line for line in forge_out.splitlines()
        if "custom-errors" not in line and "getfoundry.sh/forge/linting" not in line
    )
    print(forge_out)

    log_tmp = CONTRACTS / "cache" / "invariant" / "forge_output.txt"
    log_tmp.parent.mkdir(parents=True, exist_ok=True)
    log_tmp.write_text(forge_out, encoding="utf-8")
    try:
        cov_ok, cov_text = check(STATS, log_tmp)
    except SystemExit as e:  # malformed stats
        cov_ok, cov_text = False, f"COVERAGE CHECK: FAIL ({e})"
    print(cov_text)
    print(f"forge exit {proc.returncode}; wall time {wall:.1f} s")
    stats_sha = hashlib.sha256(STATS.read_bytes()).hexdigest() if STATS.exists() else "none"
    print(f"stats sha256 {stats_sha}")
    if args.keep_stats and STATS.exists():
        args.keep_stats.parent.mkdir(parents=True, exist_ok=True)
        args.keep_stats.write_bytes(STATS.read_bytes())

    if args.out:
        commit = _run(["git", "rev-parse", "HEAD"])
        dirty = _run(["git", "status", "--porcelain"])
        header = [
            "# Invariant campaign: PaymentChannel (contracts/test/invariant)",
            f"date_utc: {started.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            f"commit: {commit}" + (" (working tree has uncommitted changes)" if dirty else " (clean)"),
            "forge: " + " | ".join(_run(["forge", "--version"]).splitlines()),
            f"profile: {args.profile}",
            f"seed: {settings['seed']}",
            f"runs: {settings['runs']}",
            f"depth: {settings['depth']}",
            f"dictionary_weight: {settings['dictionary_weight']}",
            f"stats_sha256: {stats_sha}  (per-run handler statistics, cache/invariant/stats.jsonl)",
            f"os: {platform.system()} {platform.release()} ({platform.version()})",
            f"cpu: {cpu_name()}",
            f"wall_time_s: {wall:.1f}",
            f"forge_exit: {proc.returncode}",
            "command: FOUNDRY_PROFILE=" + args.profile + " forge test --match-path 'test/invariant/*' -vv",
            "",
            "## forge output",
            "",
        ]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text("\n".join(header) + forge_out + "\n\n## coverage check\n\n" + cov_text + "\n", encoding="utf-8")
        print(f"wrote {args.out.relative_to(ROOT) if args.out.is_absolute() else args.out}")

    return 0 if (proc.returncode == 0 and cov_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
