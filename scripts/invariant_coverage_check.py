"""Campaign-level non-vacuity check for the invariant suite (layer (c)).

`afterInvariant()` in contracts/test/invariant/PaymentChannel.invariant.t.sol appends
one JSON line of handler statistics per run to contracts/cache/invariant/stats.jsonl.
Forge calls afterInvariant once more after the campaign, replaying the last run's
sequence plus one call; that final line is not new coverage and is dropped here
(checked: it must have more calls than the line before it).

Floors. Each floor is about 1/10 of the rate the handler design gives, as a fraction
of all handler calls C. Forge picks the six actions uniformly (1/6 each); 40 % of
settle/close calls are honest, 60 % attacks (half of them single-deviation, spread over
11 dimensions, half random combinations); signature modes are 1 of 4 per signer,
voucher modes 1 of 8, open-attack and replay modes 1 of 4. So for example an honest
settle is attempted at 1/6 * 0.4 = 6.7 % of C and its floor is 0.67 %. A 10x margin
cannot be missed by binomial noise at thousands of calls, but a handler change that
makes a path (nearly) unreachable fails the check. Closed-channel targets have no
design rate (they depend on how many channels are closed); their floor is a plain
"was exercised" level of 0.1 % of C.

Also checked: every attack attempt was rejected (the I3 counter already fails the
campaign otherwise; this is a second, independent read), and the line totals add up
to the call count forge reports, when a forge log is given.

Usage: python scripts/invariant_coverage_check.py [--stats PATH] [--forge-log PATH]
Exit code 0 = all floors met, 1 = a floor missed or the stats are inconsistent.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATS = ROOT / "contracts" / "cache" / "invariant" / "stats.jsonl"

SEL = 1 / 6
HONEST = 0.40
ATTACK = 0.60
MARGIN = 10

FLOORS = {
    "open_ok": SEL / MARGIN,
    "settle_ok": SEL * HONEST / MARGIN,
    "close_ok": SEL * HONEST / MARGIN,
    "sig_mode": 2 * SEL * ATTACK / 4 / MARGIN,  # settle+close attacks, 1 of 4 modes
    "voucher_mode": 2 * SEL * ATTACK / 8 / MARGIN,
    "open_attack_mode": SEL / 4 / MARGIN,
    "replay_mode": SEL / 4 / MARGIN,
    "closed_target": 0.001,
    # half of the attacks are single-deviation, spread over 11 dimensions
    "single_dim": 2 * SEL * ATTACK / 2 / 11 / MARGIN,
}
SINGLE_DIMS = [
    "device sig only", "gateway sig only", "merchant sig only",
    "stale nonce only", "amount <= paid only", "amount > deposit only", "other channel only",
    "expired only", "wrong chainId only", "wrong contract only", "closed channel, valid voucher",
]

SIG_ROLES = ["device", "gateway", "merchant"]
SIG_MODES = ["valid", "foreign", "attacker", "corrupt"]
VOUCHER_MODES = [
    "correct", "stale_nonce", "low_amount", "over_deposit",
    "other_channel", "expired", "wrong_chain", "wrong_contract",
]
OPEN_ATTACK_MODES = ["wrong_signer", "payout_mismatch", "expired_consent", "zero_payout"]
REPLAY_MODES = ["same_settle", "same_close", "other_settle", "other_close"]
ACTIONS = ["openChannel", "openAttack", "settle", "close", "replay", "warp"]


def _add(a, b):
    if isinstance(a, list):
        return [_add(x, y) for x, y in zip(a, b)]
    return a + b


def load(stats: Path) -> tuple[list[dict], dict]:
    rows = [json.loads(line) for line in stats.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 2:
        raise SystemExit(f"stats file has {len(rows)} lines; expected runs + 1")
    last, prev = rows[-1], rows[-2]
    if sum(last["actions"]) <= sum(prev["actions"]):
        raise SystemExit("last stats line is not the post-campaign replay (unexpected format)")
    rows = rows[:-1]
    total = rows[0]
    for r in rows[1:]:
        total = {k: _add(total[k], r[k]) for k in total}
    return rows, total


def check(stats: Path, forge_log: Path | None) -> tuple[bool, str]:
    rows, t = load(stats)
    calls = sum(t["actions"])
    out: list[str] = []
    ok = True

    def floor(name: str, value: int, key: str) -> None:
        nonlocal ok
        need = FLOORS[key] * calls
        good = value >= need
        ok &= good
        out.append(f"  {'ok  ' if good else 'FAIL'} {name:<48} {value:>9}  (floor {need:,.0f})")

    out.append(f"runs (stats lines, replay line dropped): {len(rows)}")
    out.append(f"handler calls C: {calls}")
    if forge_log is not None:
        m = re.search(r"runs: (\d+), calls: (\d+), reverts: (\d+)", forge_log.read_text(encoding="utf-8", errors="replace"))
        if not m:
            ok = False
            out.append("  FAIL forge log has no 'runs/calls/reverts' line")
        else:
            runs, fcalls, reverts = map(int, m.groups())
            same = runs == len(rows) and fcalls == calls
            ok &= same
            out.append(
                f"  {'ok  ' if same else 'FAIL'} forge reports runs {runs}, calls {fcalls}, reverts {reverts}"
                " (must equal the stats totals)"
            )
    out.append("actions: " + ", ".join(f"{a} {n}" for a, n in zip(ACTIONS, t["actions"])))
    out.append("")
    out.append("successful legitimate calls:")
    floor("open (honest, accepted)", t["open_ok"], "open_ok")
    floor("settle (honest, accepted)", t["settle_ok"], "settle_ok")
    floor("close (honest, accepted)", t["close_ok"], "close_ok")
    out.append(
        f"  info honest attempts settle/close {t['honest_attempts']}, skipped (no live channel)"
        f" {t['honest_skipped']}, open skipped (cap) {t['open_skipped']}"
    )
    out.append("")
    out.append("attacks (attempts; every one must be rejected):")
    for r, role in enumerate(SIG_ROLES):
        for m, mode in enumerate(SIG_MODES):
            floor(f"sig {role}/{mode}", t["sig_attempts"][r][m], "sig_mode")
    for i, mode in enumerate(VOUCHER_MODES):
        floor(f"voucher {mode}", t["voucher_attempts"][i], "voucher_mode")
    for i, mode in enumerate(OPEN_ATTACK_MODES):
        floor(f"open {mode}", t["open_attack_attempts"][i], "open_attack_mode")
    for i, mode in enumerate(REPLAY_MODES):
        floor(f"replay {mode}", t["replay_attempts"][i], "replay_mode")
    floor("settle/close on a closed channel", t["closed_target"][0], "closed_target")
    for i, name in enumerate(SINGLE_DIMS):
        floor(f"single deviation: {name}", t["single_attempts"][i], "single_dim")

    pairs = [
        ("attack settle/close", t["attack_attempts"], t["attack_rejected"]),
        ("closed target", t["closed_target"][0], t["closed_target"][1]),
        ("open attack", t["open_attack_attempts"], t["open_attack_rejected"]),
        ("replay", t["replay_attempts"], t["replay_rejected"]),
        ("voucher modes", t["voucher_attempts"], t["voucher_rejected"]),
        ("sig modes", t["sig_attempts"], t["sig_rejected"]),
        ("single deviations", t["single_attempts"], t["single_rejected"]),
    ]
    out.append("")
    for name, att, rej in pairs:
        same = att == rej
        ok &= same
        out.append(f"  {'ok  ' if same else 'FAIL'} {name}: attempts {att} rejected {rej}")
    out.append(
        f"  info attack settle/close total {sum(t['attack_attempts'])}, "
        f"rejected {sum(t['attack_rejected'])}; replay skipped (nothing stored yet) {t['replay_skipped']}"
    )
    out.append("")
    out.append("COVERAGE CHECK: " + ("PASS" if ok else "FAIL"))
    return ok, "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stats", type=Path, default=DEFAULT_STATS)
    ap.add_argument("--forge-log", type=Path, default=None)
    args = ap.parse_args()
    ok, text = check(args.stats, args.forge_log)
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
