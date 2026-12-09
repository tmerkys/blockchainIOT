"""Mutation check for the invariant suite: inject known faults, confirm the campaign catches them.

    python scripts/mutation_check.py [--seed 0x5eed2026] [--only M1,M4] [--out experiments/results/mutation_<date>.md]

contracts/src is NEVER modified. Each mutant is applied to a copy of contracts/
(src, test, foundry.toml) in a temporary directory that points at the repo's
contracts/lib; the copy is deleted afterwards. A baseline run of the unmodified copy
goes first and must pass, otherwise the mutant results mean nothing.

Each mutant is a single textual replacement that must match exactly once in
src/PaymentChannel.sol (the script refuses to run otherwise, so a refactor of the
contract cannot silently turn a mutant into a no-op). The campaign is the fast
default profile (256 runs x depth 50) with a fixed fuzz seed, invariant tests only.

Reported per mutant: detected yes/no, which invariants broke, the failure reason, and
the failing sequence length as forge reports it (original = calls in the failing run
up to the violation, shrunk = after forge's shrinking).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
TARGET = "src/PaymentChannel.sol"


@dataclass
class Mutant:
    id: str
    description: str
    expected: str
    old: str
    new: str


MUTANTS = [
    Mutant("M1", "gateway signature check removed", "I3",
           '        require(digest.recoverCalldata(sigGateway) == ch.gateway, "bad gateway sig");\n', ""),
    Mutant("M2", "merchant signature check removed", "I3",
           '        require(digest.recoverCalldata(sigMerchant) == ch.merchant, "bad merchant sig");\n', ""),
    Mutant("M3", "device signature check removed", "I3",
           '        require(digest.recoverCalldata(sigDevice) == ch.device, "bad device sig");\n', ""),
    Mutant("M4", "settle() pays merchant instead of payout", "I2",
           '        (bool ok,) = ch.payout.call{value: delta}("");\n',
           '        (bool ok,) = ch.merchant.call{value: delta}("");\n'),
    Mutant("M5", "cumulativeAmount <= deposit check removed", "I1/I6",
           '        require(v.cumulativeAmount <= ch.deposit, "exceeds deposit");\n', ""),
    Mutant("M6", "v.nonce > ch.nonce check removed", "I4 (and/or I3)",
           '        require(v.nonce > ch.nonce, "stale nonce");\n', ""),
    Mutant("M7", "close() refunds msg.sender instead of funder", "I2",
           '            (bool refundOk,) = funder.call{value: refund}("");\n',
           '            (bool refundOk,) = msg.sender.call{value: refund}("");\n'),
    Mutant("M8", "close() does not set closed = true", "I5 (and/or I1)",
           "        ch.closed = true;\n", ""),
    Mutant("M9", "open() does not check the merchant consent", "I3",
           '        require(terms.recoverCalldata(merchantConsent) == merchant, "bad merchant consent");\n', ""),
]


@dataclass
class Result:
    mutant: Mutant | None
    compiled: bool
    passed: bool
    broken: list[str] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)
    seq: dict[str, tuple[int, int]] = field(default_factory=dict)
    calls: str = "?"
    calls_to_failure: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    log_tail: str = ""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def src_digest() -> str:
    h = hashlib.sha256()
    for p in sorted((CONTRACTS / "src").rglob("*")):
        if p.is_file():
            h.update(p.relative_to(CONTRACTS).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def make_copy(tmp: Path) -> None:
    for d in ("src", "test"):
        shutil.copytree(CONTRACTS / d, tmp / d)
    lib = (CONTRACTS / "lib").resolve().as_posix()
    toml = (CONTRACTS / "foundry.toml").read_text(encoding="utf-8")
    toml, n = re.subn(r'^libs = \["lib"\]', f'libs = ["{lib}"]', toml, flags=re.M)
    if n != 1:
        raise SystemExit("foundry.toml: could not rewrite libs")
    (tmp / "foundry.toml").write_text(toml, encoding="utf-8")
    (tmp / "remappings.txt").write_text(
        f"@openzeppelin/contracts/={lib}/openzeppelin-contracts/contracts/\nforge-std/={lib}/forge-std/src/\n"
    )


# None = profile default (80); set by --no-dictionary
DICT_WEIGHT: int | None = None


def run_campaign(
    tmp: Path, seed: str, mutant: Mutant | None, only: str | None = None, log_dir: Path | None = None
) -> Result:
    original = (CONTRACTS / TARGET).read_text(encoding="utf-8")
    text = original
    if mutant is not None:
        count = original.count(mutant.old)
        if count != 1:
            raise SystemExit(f"{mutant.id}: pattern matches {count} times in {TARGET}, expected exactly 1")
        text = original.replace(mutant.old, mutant.new)
    (tmp / TARGET).write_text(text, encoding="utf-8")
    shutil.rmtree(tmp / "cache" / "invariant", ignore_errors=True)

    env = dict(os.environ)
    env.pop("FOUNDRY_PROFILE", None)  # default (fast) profile
    env.pop("INVARIANT_MATRIX_NO_AFTER", None)
    env.pop("FOUNDRY_INVARIANT_DICTIONARY_WEIGHT", None)
    if DICT_WEIGHT is not None:
        env["FOUNDRY_INVARIANT_DICTIONARY_WEIGHT"] = str(DICT_WEIGHT)
    t0 = time.monotonic()
    cmd = ["forge", "test", "--match-path", "test/invariant/*", "--fuzz-seed", seed]
    if only:
        cmd += ["--match-test", only]  # campaign checks this invariant alone
        # matrix cells measure the property alone: afterInvariant's liveness assertion is off
        env["INVARIANT_MATRIX_NO_AFTER"] = "true"
    proc = subprocess.run(
        cmd,
        cwd=tmp, env=env, capture_output=True, text=True, errors="replace",
    )
    secs = time.monotonic() - t0
    out = proc.stdout + proc.stderr
    res = Result(mutant=mutant, compiled="Compiler run failed" not in out, passed=proc.returncode == 0, seconds=secs)

    summary = out.split("invariants broken", 1)[-1] if "invariants broken" in out else out
    for m in re.finditer(r"^\[FAIL(?:: (.*?))?\] (\w+)(?:\(\).*)?\s*$", summary, flags=re.M):
        name = m.group(2)
        if name not in res.broken:
            res.broken.append(name)
            res.reasons[name] = (m.group(1) or "").strip()
    for m in re.finditer(r"^\[FAIL(?:: .*?)?\] (\w+)(?:\(\))?[^\n]*\n\s*\[Sequence\] \(original: (\d+), shrunk: (\d+)\)", out, flags=re.M):
        res.seq.setdefault(m.group(1), (int(m.group(2)), int(m.group(3))))
    # single-invariant campaigns print: [FAIL: reason] / [Sequence] ... / name() (runs: R, calls: C, ...)
    iso = re.compile(
        r"^\[FAIL(?:: (.*?))?\]\s*\n\s*\[Sequence\] \(original: (\d+), shrunk: (\d+)\)(?:\n\t\t[^\n]*)*\n"
        r"\s*(\w+)\(\) \(runs: (\d+), calls: (\d+)",
        flags=re.M,
    )
    for m in iso.finditer(out):
        name = m.group(4)
        if name not in res.broken:
            res.broken.append(name)
            res.reasons[name] = (m.group(1) or "").strip()
        res.seq.setdefault(name, (int(m.group(2)), int(m.group(3))))
        res.calls_to_failure.setdefault(name, int(m.group(6)))
    m = re.search(r"runs: (\d+), calls: (\d+), reverts: (\d+)", out)
    if m:
        res.calls = f"runs {m.group(1)}, calls {m.group(2)}, reverts {m.group(3)}"
    res.log_tail = "\n".join(line for line in out.splitlines()[-15:] if "linting" not in line)
    if log_dir is not None:
        label = (mutant.id if mutant else "baseline") + (f"_{short(only)}" if only else "_combined")
        clean = "\n".join(line for line in out.splitlines() if "linting" not in line and "custom-errors" not in line)
        for path, ph in ((str(tmp), "<tmp-copy>"), (tmp.as_posix(), "<tmp-copy>"),
                         (str(ROOT), "<repo>"), (ROOT.as_posix(), "<repo>")):
            clean = clean.replace(path, ph)
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / f"{label}.txt").write_text(f"$ {' '.join(cmd)}\n\n{clean}\n", encoding="utf-8")
    return res


# afterInvariant's non-vacuity assertion. Forge reports an afterInvariant failure under the
# name of whichever invariant(s) the campaign checks, so it is told apart by its message.
AFTER_REASON = "an authorised call was rejected"


def true_hits(r: Result) -> list[str]:
    """Invariants broken by their own assertion (not by afterInvariant)."""
    return [b for b in r.broken if AFTER_REASON not in r.reasons.get(b, "")]


def after_hit(r: Result) -> bool:
    return any(AFTER_REASON in r.reasons.get(b, "") for b in r.broken)


def short(name: str) -> str:
    m = re.match(r"invariant_(I\d)_", name)
    return m.group(1) if m else name


INVARIANTS = [
    "invariant_I1_conservation",
    "invariant_I2_onlyPayoutAndFunder",
    "invariant_I3_noUnauthorisedSuccess",
    "invariant_I4_monotonic",
    "invariant_I5_closedImmutable",
    "invariant_I6_solvency",
]


def render_matrix(matrix: dict[str, dict[str, Result]], baselines: dict[str, Result]) -> str:
    head = "| Mutant | " + " | ".join(short(i) for i in INVARIANTS) + " | Detected by (of I1–I6) |"
    lines = [
        "",
        "## Isolated detection matrix",
        "",
        "Each cell is a separate campaign (same profile and seed) that checks ONE invariant alone",
        "(`forge test --match-test <invariant>`): whether that property by itself detects the mutant.",
        "'yes: N calls (o/s)': N = handler calls the campaign made up to and including the failing run",
        "(forge's `calls` at failure), o/s = failing sequence original / shrunk length. In the combined",
        "campaign above forge stops at the first broken invariant, so only invariants that break on the",
        "same call are listed there. In matrix cells afterInvariant's liveness assertion is switched off",
        "(env INVARIANT_MATRIX_NO_AFTER), so a cell measures the property alone over the full campaign.",
        "Raw forge output of every campaign: the _logs folder next to this file.",
        "",
        "Isolated baselines (unmodified copy): "
        + ", ".join(f"{short(i)} {'PASS' if baselines[i].passed else 'FAIL'}" for i in INVARIANTS),
        "",
        head,
        "|---|" + "---|" * len(INVARIANTS) + "---|",
    ]
    for mid, row in matrix.items():
        cells, by = [], []
        for inv in INVARIANTS:
            r = row[inv]
            o, s = r.seq.get(inv, ("?", "?"))
            c = r.calls_to_failure.get(inv, "?")
            if r.compiled and not r.passed and inv in true_hits(r):
                by.append(short(inv))
                cells.append(f"yes: {c} calls ({o}/{s})")
            elif r.compiled and after_hit(r):
                cells.append(f"no (aI: {c} calls)")
            else:
                cells.append("no" if r.compiled else "compile error")
        lines.append(f"| {mid} | " + " | ".join(cells) + f" | {', '.join(by) or 'none'} ({len(by)} of 6) |")
    return "\n".join(lines) + "\n"


def render(results: list[Result], baseline: Result, seed: str, started: dt.datetime, before: str, after: str) -> str:
    detected = sum(1 for r in results if r.compiled and not r.passed and true_hits(r))
    lines = [
        "# Mutation check: invariant suite (contracts/test/invariant)",
        "",
        f"- date_utc: {started.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"- commit: {_git(['rev-parse', 'HEAD'])}"
        + (" (working tree has uncommitted changes)" if _git(["status", "--porcelain"]) else " (clean)"),
        "- forge: " + " | ".join(_cmd(["forge", "--version"]).splitlines()),
        f"- campaign: default (fast) profile, 256 runs x depth 50, invariant tests only, fuzz seed {seed}, "
        f"fuzz dictionary_weight {DICT_WEIGHT if DICT_WEIGHT is not None else '80 (default)'}",
        f"- os: {platform.system()} {platform.release()}",
        "- method: each mutant is one textual replacement in a temporary copy of contracts/ "
        "(contracts/src is never written); script `scripts/mutation_check.py`",
        f"- contracts/src sha256 before {before[:16]}..., after {after[:16]}... "
        + ("(unchanged)" if before == after else "(CHANGED: investigate)"),
        "",
        f"Baseline (unmodified copy): {'PASS' if baseline.passed else 'FAIL'}, {baseline.calls}, {baseline.seconds:.0f} s",
        "",
        f"**Detected by at least one of I1–I6: {detected} of {len(results)} mutants.**",
        "",
        "Combined campaign (all six invariants and afterInvariant checked together, as in the paper run).",
        "",
        "| Mutant | Change | Expected | Detected | Broken invariants | afterInvariant | Failing sequence (original / shrunk calls) | Reason | Time |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        m = r.mutant
        assert m is not None
        if not r.compiled:
            det, broken, aI, seqs, reason = "COMPILE ERROR", "-", "-", "-", "-"
        else:
            hits = true_hits(r)
            det = "yes" if (not r.passed and hits) else ("aI only" if after_hit(r) else "**no**")
            broken = ", ".join(short(b) for b in hits) or "-"
            aI = "failed" if after_hit(r) else "ok"
            seqs = "; ".join(f"{short(b)} {r.seq[b][0]} / {r.seq[b][1]}" for b in hits if b in r.seq) or "-"
            reason = "; ".join(r.reasons.get(b, "") for b in hits[:1]) or "-"
        reason = reason.replace("|", "\\|")
        lines.append(
            f"| {m.id} | {m.description} | {m.expected} | {det} | {broken} | {aI} | {seqs} | {reason} | {r.seconds:.0f} s |"
        )
    lines += [
        "",
        "Sequence lengths are forge's: *original* is the number of handler calls in the failing run up to the",
        "violation, *shrunk* the length after forge's shrinker. Each campaign stops checking an invariant once",
        "it has broken, so the other broken invariants are listed with their own sequences.",
    ]
    return "\n".join(lines) + "\n"


def _cmd(cmd: list[str]) -> str:
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, errors="replace").stdout.strip()


def _git(args: list[str]) -> str:
    return _cmd(["git", *args])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", default="0x5eed2026")
    ap.add_argument("--only", default="", help="comma-separated mutant ids, default all")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--matrix", action="store_true", help="also run each mutant against each invariant alone")
    ap.add_argument("--logs", type=Path, default=None, help="save raw forge output per campaign here")
    ap.add_argument("--no-dictionary", action="store_true", help="fuzz dictionary off (dictionary_weight = 0)")
    args = ap.parse_args()
    global DICT_WEIGHT
    if args.no_dictionary:
        DICT_WEIGHT = 0
    if args.logs is None and args.out is not None:
        args.logs = args.out.with_name(args.out.stem + "_logs")
    if args.logs is not None and args.logs.exists():
        shutil.rmtree(args.logs)

    chosen = [m for m in MUTANTS if not args.only or m.id in args.only.split(",")]
    before = src_digest()
    started = dt.datetime.now(dt.timezone.utc)
    tmp = Path(tempfile.mkdtemp(prefix="mutation_"))
    try:
        make_copy(tmp)
        print("baseline ...", flush=True)
        baseline = run_campaign(tmp, args.seed, None, None, args.logs)
        print(f"  baseline {'PASS' if baseline.passed else 'FAIL'} ({baseline.calls}, {baseline.seconds:.0f} s)", flush=True)
        if not baseline.passed:
            print(baseline.log_tail)
            raise SystemExit("baseline failed: mutant results would be meaningless")
        results = []
        for m in chosen:
            print(f"{m.id} {m.description} ...", flush=True)
            r = run_campaign(tmp, args.seed, m, None, args.logs)
            results.append(r)
            print(f"  -> {'detected' if (not r.passed and true_hits(r)) else 'NOT DETECTED by I1-I6'}: "
                  f"{', '.join(r.broken) or '-'} ({r.seconds:.0f} s)", flush=True)
            if not r.compiled:
                print(r.log_tail)
        matrix: dict[str, dict[str, Result]] = {}
        baselines: dict[str, Result] = {}
        if args.matrix:
            for inv in INVARIANTS:
                baselines[inv] = run_campaign(tmp, args.seed, None, inv, args.logs)
                print(f"  isolated baseline {short(inv)} {'PASS' if baselines[inv].passed else 'FAIL'}", flush=True)
                if not baselines[inv].passed:
                    raise SystemExit(f"isolated baseline {inv} failed")
            for m in chosen:
                matrix[m.id] = {}
                for inv in INVARIANTS:
                    r = run_campaign(tmp, args.seed, m, inv, args.logs)
                    matrix[m.id][inv] = r
                    hit = not r.passed and inv in true_hits(r)
                    print(f"  {m.id} x {short(inv)}: {'yes' if hit else 'no'} ({r.seconds:.0f} s)", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    after = src_digest()
    report = render(results, baseline, args.seed, started, before, after)
    if args.matrix:
        report += render_matrix(matrix, baselines)
    print()
    print(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")
    if before != after:
        print("ERROR: contracts/src changed during the run")
        return 2
    return 0 if all(r.compiled and not r.passed and true_hits(r) for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
