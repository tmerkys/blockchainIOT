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


def _session_segment_timestamp_v1(fields: dict[str, Any]) -> bytes:
    """toll (v3.1 G1): keccak256(keccak256(sessionId) ‖ segmentId:uint256 ‖ timestamp:uint64).

    `segmentId` is the CUMULATIVE segment count of the session, the same number as
    `cumulativeUnits`, and must equal it. The spec's formula names a segment id;
    making it the cumulative count binds the plaintext units the gateway and the
    operator check to the device-signed voucher (docs/decisions.md, G1). The byte
    layout is the v2 one; the profile (one per gateway, merchant and channel) says
    which scheme a serviceRef was built with.
    """
    if "segmentId" not in fields:
        raise ValueError("segmentId missing")
    if int(fields["segmentId"]) != int(fields["cumulativeUnits"]):
        raise ValueError("segmentId must equal cumulativeUnits (the cumulative segment count)")
    return _session_cumulative_timestamp_v2(fields)


def _session_requests_timestamp_v1(fields: dict[str, Any]) -> bytes:
    """agent_compute (v3.1 G3): keccak256(keccak256(sessionId) ‖ cumulativeRequests:uint256 ‖
    timestamp:uint64). `cumulativeRequests` (requests served so far in the session) must equal
    `cumulativeUnits`, as for toll's segmentId: the count is bound to the signed voucher."""
    if "cumulativeRequests" not in fields:
        raise ValueError("cumulativeRequests missing")
    if int(fields["cumulativeRequests"]) != int(fields["cumulativeUnits"]):
        raise ValueError("cumulativeRequests must equal cumulativeUnits")
    return _session_cumulative_timestamp_v2(fields)


def tower_id_hash(tower_id: str) -> bytes:
    """sensor_data (v3.1 G2): towerId is a UTF-8 string; everywhere it is hashed or signed
    it appears as keccak256(utf8(towerId)), 32 bytes (serviceRef and SensorReading)."""
    if not isinstance(tower_id, str) or not tower_id:
        raise ValueError("towerId must be a non-empty string")
    return keccak(tower_id.encode("utf-8"))


def _bytes32(value: Any, name: str) -> bytes:
    raw = bytes.fromhex(value.removeprefix("0x")) if isinstance(value, str) else bytes(value)
    if len(raw) != 32:
        raise ValueError(f"{name} must be 32 bytes")
    return raw


def _reading_tower_count_timestamp_v1(fields: dict[str, Any]) -> bytes:
    """sensor_data (v3.1 G2): keccak256(readingHash:bytes32 ‖ keccak256(utf8 towerId):bytes32
    ‖ cumulativeReadings:uint256 ‖ timestamp:uint64).

    `cumulativeReadings` is the session's reading count, equal to `cumulativeUnits` (the
    name every check uses), so the count the gateway and the buyer check is bound to the
    signed voucher (author's answer, G0 point 2). `sessionId` travels in plaintext only.
    """
    if int(fields.get("cumulativeReadings", -1)) != int(fields["cumulativeUnits"]):
        raise ValueError("cumulativeReadings must equal cumulativeUnits")
    units = int(fields["cumulativeUnits"])
    ts = int(fields["timestamp"])
    if not 0 <= units <= UINT256_MAX:
        raise ValueError("cumulativeReadings out of uint256 range")
    if not 0 <= ts <= UINT64_MAX:
        raise ValueError("timestamp out of uint64 range")
    return keccak(_bytes32(fields["readingHash"], "readingHash") + tower_id_hash(fields["towerId"])
                  + units.to_bytes(32, "big") + ts.to_bytes(8, "big"))


SERVICE_REF_SCHEMES: dict[str, Callable[[dict[str, Any]], bytes]] = {
    "session_cumulative_timestamp_v2": _session_cumulative_timestamp_v2,
    "session_segment_timestamp_v1": _session_segment_timestamp_v1,
    "reading_tower_count_timestamp_v1": _reading_tower_count_timestamp_v1,
    "session_requests_timestamp_v1": _session_requests_timestamp_v1,
}

# Plaintext fields a scheme needs on the wire besides sessionId/cumulativeUnits/timestamp,
# as a function of the cumulative units. Empty for v2, so ev_charging's wire is unchanged.
SERVICE_REF_EXTRAS: dict[str, Callable[[int], dict[str, Any]]] = {
    "session_cumulative_timestamp_v2": lambda units: {},
    "session_segment_timestamp_v1": lambda units: {"segmentId": units},
    # seller-first: the sensor builds the fields (reading, tower), not the buyer's agent
    "reading_tower_count_timestamp_v1": lambda units: {"cumulativeReadings": units},
    "session_requests_timestamp_v1": lambda units: {"cumulativeRequests": units},
}

SIMULATOR_KINDS = ("kwh_meter", "segment_counter", "sensor_sampler", "request_counter")
"""kwh_meter: EV charger (v3). segment_counter: road segments at a vehicle speed (v3.1 G1).
Both are a rate model that `shared/charger.py` integrates: a rate in display units per
hour (kW, or km/h) times units per display unit (mWh per kWh, or segments per km).
sensor_sampler (v3.1 G2): a sensor that takes one sample every `sample_interval_s`; a unit is
one reading (rate = 3600 / interval readings per hour, no variation).
request_counter (v3.1 G3): an AI agent's requests to an edge server at `requests_per_s`; a unit is
one served request; no physical noise (jitter 0, meter_noise 0)."""

COUNTER_KINDS = ("segment_counter", "request_counter")
"""Kinds whose attestor counts whole units: its reading is floored (a counter, not a meter)."""


# --- profile -------------------------------------------------------------------


@dataclass(frozen=True)
class Simulator:
    kind: str
    power_kw: float
    tick_seconds: float
    jitter: float
    # v3 F3: the shared charger model and each meter's own error.
    charger_seed: str = "magis-charger-v3"
    bucket_s: float = 0.1
    meter_noise: float = 0.005
    """Each meter's fixed gain error per session is drawn from ±meter_noise."""
    segment_m: float | None = None
    """segment_counter only: segment length. `power_kw` then holds the speed in km/h."""
    tower_id: str | None = None
    """sensor_sampler only: the sensor's id (UTF-8), hashed with keccak256 where it is signed."""

    @property
    def rate_per_hour(self) -> float:
        """Nominal rate in display units per hour: kW (kwh_meter) or km/h (segment_counter)."""
        return self.power_kw

    def charger(self, units_per_kwh: int = 1_000_000):
        """The shared physical model (`shared/charger.py`) this profile describes."""
        try:
            from shared.charger import ChargerModel
        except ImportError:  # device side: shared/ itself is on sys.path
            from charger import ChargerModel
        return ChargerModel(
            seed=self.charger_seed, power_kw=self.power_kw, jitter=self.jitter,
            bucket_s=self.bucket_s, units_per_kwh=units_per_kwh,
        )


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
    merchant_timing_allowance_s: float
    window: Window | None
    first_signer: str
    # v3.1: set directly in the profile for the non-kWh kinds (ev_charging derives both).
    max_units_per_second_set: float | None = None
    merchant_allowance_units: int | None = None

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
        """Largest rate an honest meter can report: rated power at the charger's
        largest upward variation, read by a meter at its largest upward gain error
        (F3: meter_noise). All derived from the simulator block, nothing hard-coded.
        v3.1: a profile may set it directly (`max_units_per_second`), e.g. toll's legal
        maximum speed; it must then be at least the honest maximum (checked at load)."""
        if self.max_units_per_second_set is not None:
            return self.max_units_per_second_set
        return self.honest_max_units_per_second

    @property
    def honest_max_units_per_second(self) -> float:
        """The derived rate above: the most an honest device can report."""
        s = self.simulator
        return s.power_kw * (1 + s.jitter) * (1 + s.meter_noise) * self.units_per_display_unit / SECONDS_PER_HOUR

    @property
    def meter_tolerance(self) -> float:
        """F3-G: relative tolerance between two meters' cumulative readings, derived:
        both gains can sit at opposite ends of ±meter_noise (2 × noise), plus 10%
        margin. ev_charging: 2 × 0.5% × 1.1 = 1.1%."""
        return 2 * self.simulator.meter_noise * 1.1

    @property
    def meter_timing_allowance_units(self) -> float:
        """F3-G: absolute allowance for the two meters' windows not lining up. The
        merchant's window runs from (its first request) to (this request), the device's
        from its first t0 to this t0, so they differ by the CHANGE in request latency
        between the session's first voucher and this one. `merchant_timing_allowance_s`
        of max-rate energy (0.25 s for ev_charging; measured hold round trips were
        36-62 ms, smoke test v3-S1). Deliberately NOT `timing_slack_s` (1 s): that let
        a device over-claim ~half a tick on a session's first voucher.
        v3.1: profiles that count whole units set `merchant_allowance_units` (>= 1)
        instead: 0.25 s at 130 km/h is 0.09 segments, so an honest one-segment
        difference would be refused (docs/decisions.md, G1)."""
        if self.merchant_allowance_units is not None:
            return float(self.merchant_allowance_units)
        return self.max_units_per_second * self.merchant_timing_allowance_s

    @property
    def counter(self) -> bool:
        """True if the attestor counts whole units (its reading is floored)."""
        return self.simulator.kind in COUNTER_KINDS

    def service_extras(self, cumulative_units: int) -> dict[str, Any]:
        """Scheme-specific plaintext fields the device sends next to the voucher."""
        return SERVICE_REF_EXTRAS[self.service_ref_scheme](cumulative_units)

    def charger(self):
        return self.simulator.charger(self.units_per_display_unit)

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
    kind = sim["kind"]
    if kind not in SIMULATOR_KINDS:
        raise ValueError(f"profile {pid}: unknown simulator kind {kind!r}")
    if kind == "segment_counter":
        # A tick is one segment passed at the nominal speed (100 m at 90 km/h -> 4 s), so
        # the speed sets both the rate model and the tick. The rate model then counts
        # segments: km/h x (1000 / segment_m) segments per km.
        speed, seg = float(sim["speed_kmh"]), float(sim["segment_m"])
        if speed <= 0 or seg <= 0:
            raise ValueError(f"profile {pid}: bad speed_kmh / segment_m")
        if int(raw["units_per_display_unit"]) * seg != 1000:
            raise ValueError(f"profile {pid}: units_per_display_unit must be 1000 / segment_m (segments per km)")
        rate, tick = speed, seg / 1000 / speed * SECONDS_PER_HOUR
    elif kind == "request_counter":
        rps = float(sim["requests_per_s"])
        if rps <= 0 or int(raw["units_per_display_unit"]) != 1:
            raise ValueError(f"profile {pid}: requests_per_s > 0 and units_per_display_unit 1 (one request)")
        if float(sim.get("jitter", 0.0)) or float(sim.get("meter_noise", 0.0)):
            raise ValueError(f"profile {pid}: a request count has no physical noise (jitter and meter_noise 0)")
        rate, tick, seg = rps * SECONDS_PER_HOUR, 1 / rps, None
    elif kind == "sensor_sampler":
        interval = float(sim["sample_interval_s"])
        if interval <= 0 or int(raw["units_per_display_unit"]) != 1:
            raise ValueError(f"profile {pid}: sample_interval_s > 0 and units_per_display_unit 1 (one reading)")
        tower_id_hash(str(sim["tower_id"]))  # validates
        rate, tick, seg = SECONDS_PER_HOUR / interval, interval, None
    else:
        rate, tick, seg = float(sim["power_kw"]), float(sim["tick_seconds"]), None
    simulator = Simulator(
        kind=kind, power_kw=rate,
        tick_seconds=tick, jitter=float(sim["jitter"]),
        charger_seed=str(sim.get("charger_seed", "magis-charger-v3")),
        bucket_s=float(sim.get("bucket_s", 0.1)),
        meter_noise=float(sim.get("meter_noise", 0.0 if kind in ("sensor_sampler", "request_counter") else 0.005)),
        segment_m=seg,
        tower_id=str(sim["tower_id"]) if kind == "sensor_sampler" else None,
    )
    if simulator.power_kw <= 0 or simulator.tick_seconds <= 0 or not 0 <= simulator.jitter < 1:
        raise ValueError(f"profile {pid}: bad simulator parameters")
    if not 0 <= simulator.meter_noise < 0.1 or simulator.bucket_s <= 0:
        raise ValueError(f"profile {pid}: bad meter_noise / bucket_s")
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
    max_ups = raw.get("max_units_per_second")
    allowance_units = raw.get("merchant_allowance_units")
    if kind != "kwh_meter" and max_ups is None:
        raise ValueError(f"profile {pid}: {kind} needs max_units_per_second set directly")
    # The allowance is the attestor's tolerance against the BUYER's meter. A seller-first
    # profile has no such comparison (the seller is the source and the buyer counts), so it
    # is required only for buyer-first kinds other than kwh_meter.
    if kind != "kwh_meter" and raw["first_signer"] == "buyer" and allowance_units is None:
        raise ValueError(f"profile {pid}: {kind} needs merchant_allowance_units set directly")
    if allowance_units is not None and (int(allowance_units) != allowance_units or allowance_units < 1):
        raise ValueError(f"profile {pid}: merchant_allowance_units must be a whole number >= 1")
    profile = ServiceProfile(
        id=pid, unit=raw["unit"], units_per_display_unit=int(raw["units_per_display_unit"]),
        price_wei=wei, price_per_units=per, service_ref_scheme=raw["service_ref"],
        simulator=simulator, timing_slack_s=float(raw.get("timing_slack_s", 1.0)), burst_capacity_s=burst,
        merchant_timing_allowance_s=float(raw.get("merchant_timing_allowance_s", 0.25)),
        window=window, first_signer=raw["first_signer"],
        max_units_per_second_set=None if max_ups is None else float(max_ups),
        merchant_allowance_units=None if allowance_units is None else int(allowance_units),
    )
    if max_ups is not None and profile.max_units_per_second < profile.honest_max_units_per_second:
        raise ValueError(
            f"profile {pid}: max_units_per_second {max_ups} is below what an honest device can report "
            f"({profile.honest_max_units_per_second:.4f}); every honest session would be implausible_rate"
        )
    return profile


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
