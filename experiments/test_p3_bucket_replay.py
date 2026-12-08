"""The P3 bucket explanation (report_v3_1.md) holds for the real gateway policy code."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experiments.p3_bucket_replay import run, run_fresh  # noqa: E402


def test_full_bucket_unit_level_vs_frozen_full_stack():
    unit = run("unit_level", factor=160 / 90, idle=41.0, attestor_at=8.98)
    full = run("full_stack", factor=160 / 90, idle=41.0, attestor_at=8.98)
    assert unit["code"] == full["code"] == "implausible_rate"
    assert unit["refused_at_s"] == 121.5
    # frozen at the last countersigned voucher: the 10.83-segment cap against the full 0.444 seg/s claim
    assert full["refused_at_s"] == 31.5 and full["last_committed_at_s"] == 6.75


def test_fresh_channel_is_the_same_in_both_modes():
    assert run_fresh("unit_level", attestor_at=8.98)["refused_at_s"] == run_fresh("full_stack", attestor_at=8.98)["refused_at_s"] == 13.5
