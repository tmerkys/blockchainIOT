"""Service profiles (v3, F2): one definition of price, serviceRef and limits per scenario.

The device prices and hashes from a profile; the gateway re-derives both from the
same profile and checks plausibility against limits *derived from the simulator's
own parameters* (no hard-coded headroom). See `config/service_profiles.json`.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from eth_utils import keccak

PROFILES_FILE = Path(__file__).resolve().parent.parent / "config" / "service_profiles.json"
DEFAULT_PROFILE = "ev_charging"
SECONDS_PER_HOUR = 3600
UINT64_MAX = 2**64 - 1
UINT256_MAX = 2**256 - 1


# --- serviceRef schemes --------------------------------------------------------


def _session_cumulative_timestamp_v2(fields: dict[str, Any]) -> bytes:
    """keccak256(keccak256(sessionId) ‖ cumulativeUnits:uint256 ‖ timestamp:uint64).

    Byte-for-byte the v2 format of `device/sensor.service_ref` (fixed widths so
    the concatenation is unambiguous). Kept separate so `shared/` does not
    import `device/`; `device/test_*` checks the two agree.
    """
    session_id = fields["sessionId"]
    units = int(fields["cumulativeUnits"])
    ts = int(fields["timestamp"])
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("sessionId must be a non-empty string")
    if not 0 <= units <= UINT256_MAX:
        raise ValueError("cumulativeUnits out of uint256 range")
    if not 0 <= ts <= UINT64_MAX:
        raise ValueError("timestamp out of uint64 range")
    return keccak(keccak(text=session_id) + units.to_bytes(32, "big") + ts.to_bytes(8, "big"))


SERVICE_REF_SCHEMES: dict[str, Callable[[dict[str, Any]], bytes]] = {
    "session_cumulative_timestamp_v2": _session_cumulative_timestamp_v2,
}


# --- profile -------------------------------------------------------------------


@dataclass(frozen=True)
class Simulator:
    kind: str
    power_kw: float
    tick_seconds: float
    jitter: float


@dataclass(frozen=True)
class Window:
    window_s: float
    max_wei: int


@dataclass(frozen=True)
class ServiceProfile:
    id: str
    unit: str
    units_per_display_unit: int
    price_wei: int
    price_per_units: int
    service_ref_scheme: str
    simulator: Simulator
    timing_slack_s: float
    burst_capacity_s: float
    window: Window | None
    first_signer: str

    # -- pricing --

    def amount(self, units: int) -> int:
        """Wei owed for `units` (floor). >= 1 wei per unit is enforced at load."""
        return units * self.price_wei // self.price_per_units

    # -- serviceRef --

    def service_ref(self, fields: dict[str, Any]) -> bytes:
        return SERVICE_REF_SCHEMES[self.service_ref_scheme](fields)

    # -- plausibility limits, derived from the simulator --

    @property
    def max_units_per_second(self) -> float:
        """Physical maximum: rated power at the meter's largest upward variation."""
        s = self.simulator
        return s.power_kw * (1 + s.jitter) * self.units_per_display_unit / SECONDS_PER_HOUR

    @property
    def slack_s(self) -> float:
        """Allowance on top of elapsed time: one tick (energy delivered before the
        gateway could see anything) plus timing slack (whole-second timestamps,
        network jitter)."""
        return self.simulator.tick_seconds + self.timing_slack_s

    @property
    def capacity_units(self) -> float:
        """Token-bucket cap: `burst_capacity_s` of max-rate energy (F2 fix)."""
        return self.max_units_per_second * self.burst_capacity_s

    def max_units(self, elapsed_s: float) -> int:
        return math.ceil(self.max_units_per_second * (max(elapsed_s, 0.0) + self.slack_s))


def _parse(pid: str, raw: dict[str, Any]) -> ServiceProfile:
    sim = raw["simulator"]
    simulator = Simulator(
        kind=sim["kind"], power_kw=float(sim["power_kw"]),
        tick_seconds=float(sim["tick_seconds"]), jitter=float(sim["jitter"]),
    )
    if simulator.power_kw <= 0 or simulator.tick_seconds <= 0 or not 0 <= simulator.jitter < 1:
        raise ValueError(f"profile {pid}: bad simulator parameters")
    price = raw["price"]
    wei, per = int(price["wei"]), int(price["per_units"])
    if per <= 0 or wei < per:
        # D: every base unit must be worth >= 1 wei, so each tick (>= 1 unit)
        # raises cumulativeAmount by >= 1 wei and never trips "not monotonic".
        raise ValueError(f"profile {pid}: price must be >= 1 wei per unit")
    if raw["service_ref"] not in SERVICE_REF_SCHEMES:
        raise ValueError(f"profile {pid}: unknown service_ref scheme {raw['service_ref']!r}")
    burst = float(raw.get("burst_capacity_s", 30.0))
    slack = simulator.tick_seconds + float(raw.get("timing_slack_s", 1.0))
    if burst < slack:
        raise ValueError(f"profile {pid}: burst_capacity_s {burst} < slack {slack} (first tick would never fit)")
    win = raw.get("max_amount_per_window")
    window = Window(float(win["window_s"]), int(win["max_wei"])) if win else None
    if raw.get("first_signer") not in ("buyer", "seller"):
        raise ValueError(f"profile {pid}: first_signer must be buyer or seller")
    return ServiceProfile(
        id=pid, unit=raw["unit"], units_per_display_unit=int(raw["units_per_display_unit"]),
        price_wei=wei, price_per_units=per, service_ref_scheme=raw["service_ref"],
        simulator=simulator, timing_slack_s=float(raw.get("timing_slack_s", 1.0)), burst_capacity_s=burst,
        window=window, first_signer=raw["first_signer"],
    )


def load_profiles(path: Path | str | None = None) -> dict[str, ServiceProfile]:
    data = json.loads(Path(path or PROFILES_FILE).read_text(encoding="utf-8"))
    return {pid: _parse(pid, raw) for pid, raw in data.items() if not pid.startswith("_")}


def get_profile(profile_id: str | None = None, path: Path | str | None = None) -> ServiceProfile:
    pid = profile_id or os.environ.get("SERVICE_PROFILE") or DEFAULT_PROFILE
    profiles = load_profiles(path)
    if pid not in profiles:
        raise KeyError(f"unknown service profile {pid!r}; known: {', '.join(sorted(profiles))}")
    return profiles[pid]


def profile_from_dict(pid: str, raw: dict[str, Any]) -> ServiceProfile:
    """For tests: a profile built in code instead of read from the file."""
    return _parse(pid, raw)
