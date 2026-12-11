"""Simulated kWh meter — the service-event source for the device agent.

Stands in for the energy meter of an EV charging station. Produces one
`SensorEvent` per charging tick, each carrying the cumulative energy delivered
in the session so far. `t0` (the first instrumentation mark, see the paper) is
stamped here, at the instant the event fires, on the Pi's clock.

Energy is carried as an integer count of milliwatt-hours, never a float:
`serviceRef` is a keccak hash over the raw numbers, and device, gateway and
merchant have to hash byte-identical input to agree on it. Floats do not
survive that requirement across languages or JSON round-trips.
"""

from __future__ import annotations

import math
import random
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

from eth_utils import keccak

# Milliwatt-hours per kWh. 1 mWh over a 2 s tick of a 50 kW charger is ~0.004%
# of the tick, so the integer rounding below is far below meter accuracy.
MWH_PER_KWH = 1_000_000

SECONDS_PER_HOUR = 3600

UINT64_MAX = 2**64 - 1
UINT256_MAX = 2**256 - 1


def service_ref(session_id: str, cumulative_mwh: int, timestamp: int) -> bytes:
    """keccak256(sessionId ‖ kWh ‖ timestamp) — the service fact, as 32 bytes.

    Every component is encoded to a fixed width so the concatenation is
    unambiguous (a variable-length session id would let two different facts
    collide onto the same preimage):

        keccak256(session_id)        32 bytes
        cumulative_mwh as uint256    32 bytes
        timestamp as uint64           8 bytes

    Cumulative — not per-tick — energy is bound here on purpose: it is the
    quantity the voucher's `cumulativeAmount` is derived from, so anyone
    holding the service fact can recompute the amount and check it.
    """
    if not session_id:
        raise ValueError("session_id must be a non-empty string")
    if not 0 <= cumulative_mwh <= UINT256_MAX:
        raise ValueError(f"cumulative_mwh {cumulative_mwh} out of uint256 range")
    if not 0 <= timestamp <= UINT64_MAX:
        raise ValueError(f"timestamp {timestamp} out of uint64 range")

    return keccak(
        keccak(text=session_id)
        + cumulative_mwh.to_bytes(32, "big")
        + timestamp.to_bytes(8, "big")
    )


@dataclass(frozen=True)
class SensorEvent:
    """One charging tick: a metered energy reading plus its `t0` mark."""

    session_id: str
    sequence: int
    """1-based index of this tick within the session."""

    energy_mwh: int
    """Energy delivered by this tick alone."""

    cumulative_mwh: int
    """Energy delivered by the session so far, including this tick."""

    timestamp: int
    """Wall-clock second the reading is attributed to; part of `serviceRef`."""

    t0_ns: int
    """Mark t0 — wall clock (`time.time_ns`), comparable to the gateway's marks
    only as far as chrony keeps the two hosts in step. See `docs/replication.md`."""

    t0_mono_ns: int
    """Mark t0 on the monotonic clock. Immune to NTP steps, so device-local
    deltas (t1 - t0, the signing cost) should be computed from this pair."""

    service_ref: bytes = field(init=False)

    def __post_init__(self) -> None:
        if self.energy_mwh <= 0:
            raise ValueError("energy_mwh must be positive, else cumulative energy stalls")
        if self.cumulative_mwh < self.energy_mwh:
            raise ValueError("cumulative_mwh cannot be smaller than this tick's energy")
        object.__setattr__(
            self,
            "service_ref",
            service_ref(self.session_id, self.cumulative_mwh, self.timestamp),
        )

    @property
    def kwh(self) -> float:
        """This tick's energy in kWh. Display only — never hash or price this."""
        return self.energy_mwh / MWH_PER_KWH

    @property
    def cumulative_kwh(self) -> float:
        """Session energy in kWh. Display only — never hash or price this."""
        return self.cumulative_mwh / MWH_PER_KWH


class KwhMeter:
    """Simulated meter of a charging station, one session at a time.

    Deterministic when constructed with a `seed`, which is what the experiment
    runner wants: the same seed replays the same energy series, so a latency
    difference between conditions cannot be an artefact of different amounts.
    """

    def __init__(
        self,
        *,
        power_kw: float = 50.0,
        tick_seconds: float = 2.0,
        jitter: float = 0.05,
        seed: int | None = None,
        clock: str = "nominal",
        charger=None,
        meter_noise: float = 0.0,
        time_fn=time.time,
    ) -> None:
        """`clock="nominal"` (v2): every tick is `tick_seconds` of energy, rounded per
        tick, whatever the real gap. `clock="wall"` (v3, F2-D): a tick is the energy of
        the real time since the previous tick, accumulated exactly and floored, so the
        rounding remainder carries forward instead of being lost or inflated; each tick
        still bills >= 1 unit so `cumulativeAmount` always rises. With `--gap 0` runs
        that keeps the claimed rate physical, which the gateway's policy now checks."""
        if power_kw <= 0:
            raise ValueError("power_kw must be positive")
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be positive")
        if not 0 <= jitter < 1:
            raise ValueError("jitter must be in [0, 1)")
        if clock not in ("nominal", "wall"):
            raise ValueError("clock must be 'nominal' or 'wall'")
        self.clock = clock
        self._exact_mwh = 0.0
        self._last_mono_ns: int | None = None
        # v3 F3: with a `charger` (shared/charger.py), wall-mode energy is the shared
        # model's true energy over this meter's own wall-clock window, times this
        # meter's own gain error, fixed per session within ±meter_noise.
        if charger is not None and clock != "wall":
            raise ValueError("a charger model needs clock='wall'")
        self.charger = charger
        self.meter_noise = meter_noise
        self.time_fn = time_fn
        self._t_prev_wall: float | None = None
        self.gain = 0.0

        self.power_kw = power_kw
        self.tick_seconds = tick_seconds
        self.jitter = jitter

        # Local RNG, not the global one: seeding `random` globally would make
        # the meter's determinism depend on whatever else the process draws.
        self._rng = random.Random(seed)

        self.session_id: str | None = None
        self.cumulative_mwh = 0
        self.sequence = 0

    def start_session(self, session_id: str | None = None) -> str:
        """Begin a new charging session, resetting cumulative energy to zero."""
        self.session_id = session_id or uuid.uuid4().hex
        self.cumulative_mwh = 0
        self.sequence = 0
        self._exact_mwh = 0.0
        self._last_mono_ns = None
        self._t_prev_wall = None
        self.gain = self._rng.uniform(-self.meter_noise, self.meter_noise) if self.meter_noise else 0.0
        return self.session_id

    @classmethod
    def from_profile(cls, profile, *, seed: int | None = None, clock: str = "wall") -> "KwhMeter":
        """The meter a service profile describes (`config/service_profiles.json`).

        v3.1: a `segment_counter` profile (toll) gets a `SegmentCounter` instead: an
        odometer whose tick fires when the vehicle crosses a segment boundary. So does a
        `request_counter` (agent_compute, G3): a tick is one more request served, at the
        profile's request rate, counted exactly (no noise)."""
        s = profile.simulator
        if s.kind in ("segment_counter", "request_counter"):
            if clock != "wall":
                raise ValueError("a segment counter runs on the wall clock")
            return SegmentCounter(charger=profile.charger(), tick_seconds=s.tick_seconds,
                                  meter_noise=s.meter_noise, seed=seed)
        if s.kind != "kwh_meter":
            raise ValueError(f"profile {profile.id} simulates {s.kind!r}, not a kWh meter")
        if clock == "wall":
            return cls(power_kw=s.power_kw, tick_seconds=s.tick_seconds, jitter=s.jitter, seed=seed,
                       clock="wall", charger=profile.charger(), meter_noise=s.meter_noise)
        return cls(power_kw=s.power_kw, tick_seconds=s.tick_seconds, jitter=s.jitter, seed=seed, clock=clock)

    def tick(self, *, elapsed_seconds: float | None = None) -> SensorEvent:
        """Fire one service event and stamp `t0`.

        `elapsed_seconds` overrides the nominal tick length, for replaying a
        recorded session or for testing.
        """
        if self.session_id is None:
            self.start_session()
        assert self.session_id is not None  # narrowed for type checkers

        if self.charger is not None:
            return self._tick_charger(elapsed_seconds)

        now_mono_ns = time.monotonic_ns()
        if elapsed_seconds is not None:
            elapsed = elapsed_seconds
        elif self.clock == "wall" and self._last_mono_ns is not None:
            elapsed = (now_mono_ns - self._last_mono_ns) / 1e9
        else:
            elapsed = self.tick_seconds  # nominal mode, or a session's first tick
        if elapsed < 0 or (elapsed == 0 and elapsed_seconds is not None):
            raise ValueError("elapsed_seconds must be positive")
        self._last_mono_ns = now_mono_ns

        factor = 1.0 + self._rng.uniform(-self.jitter, self.jitter)
        exact = self.power_kw * (elapsed / SECONDS_PER_HOUR) * MWH_PER_KWH * factor
        if self.clock == "wall":
            # Carry the remainder: bill floor(total exact energy) minus what is already
            # billed. A tick below one unit still bills one (so the amount rises by
            # >= 1 wei, profile price >= 1 wei/unit); the exact total then catches up.
            self._exact_mwh += exact
            energy_mwh = max(math.floor(self._exact_mwh) - self.cumulative_mwh, 1)
        else:
            # v2 behaviour, unchanged: round per tick; a tick that rounds to zero
            # would leave cumulativeAmount flat (contract: "not monotonic").
            energy_mwh = max(round(exact), 1)

        self.cumulative_mwh += energy_mwh
        self.sequence += 1

        return SensorEvent(
            session_id=self.session_id,
            sequence=self.sequence,
            energy_mwh=energy_mwh,
            cumulative_mwh=self.cumulative_mwh,
            timestamp=int(time.time()),
            t0_ns=time.time_ns(),
            t0_mono_ns=time.monotonic_ns(),
        )

    def _tick_charger(self, elapsed_seconds: float | None) -> SensorEvent:
        """v3 F3: integrate the shared charger model over this meter's own window.

        The window runs from the previous tick (or, for a session's first tick, one
        nominal tick earlier) to now, on this meter's wall clock. Remainder carry and
        the >= 1 unit floor are as in F2-D.
        """
        assert self.session_id is not None
        if self._t_prev_wall is None:
            now = self.time_fn()
            t_prev = now - (self.tick_seconds if elapsed_seconds is None else elapsed_seconds)
        else:
            t_prev = self._t_prev_wall
            now = self.time_fn() if elapsed_seconds is None else t_prev + elapsed_seconds
        if now < t_prev:
            raise ValueError("clock went backwards")
        self._t_prev_wall = now
        self._exact_mwh += self.charger.energy_units(t_prev, now) * (1.0 + self.gain)
        energy_mwh = max(math.floor(self._exact_mwh) - self.cumulative_mwh, 1)
        self.cumulative_mwh += energy_mwh
        self.sequence += 1
        return SensorEvent(
            session_id=self.session_id,
            sequence=self.sequence,
            energy_mwh=energy_mwh,
            cumulative_mwh=self.cumulative_mwh,
            timestamp=int(now),
            t0_ns=int(now * 1e9),
            t0_mono_ns=time.monotonic_ns(),
        )

    def stream(self, ticks: int | None = None, *, realtime: bool = False) -> Iterator[SensorEvent]:
        """Yield events, optionally pacing them at `tick_seconds` wall time.

        `realtime=True` is what M4's 200-tick channel run wants; the default
        runs as fast as the consumer can take them, for unit tests.
        """
        emitted = 0
        while ticks is None or emitted < ticks:
            if realtime and emitted:
                time.sleep(self.tick_seconds)
            yield self.tick()
            emitted += 1

    @property
    def cumulative_kwh(self) -> float:
        """Display only — never hash or price this."""
        return self.cumulative_mwh / MWH_PER_KWH


class SegmentCounter:
    """Toll on-board unit (v3.1 G1): a simulated odometer, ticking at segment boundaries.

    The vehicle's true speed is the shared road model (`shared/charger.py`: `power_kw` is
    the speed in km/h, a unit is one segment), the same model the toll operator counts
    with. This counter integrates it on its own wall clock from the session start, applies
    its own fixed gain error (±meter_noise, like every meter), and reports
    floor(distance / segment length) as the cumulative count. A tick fires when that count
    goes up: `tick()` waits (`sleep_fn`) until the next boundary if none was crossed yet.

    Unlike the fixed-interval kWh meter there is no "at least 1 unit per tick" floor, so
    an honest count never runs ahead of the odometer: it is exactly floor(odometer) and
    lags it by < 1 segment, whatever the speed (author's review of G1; the fixed 4 s tick
    over-billed ~2 % below 90 km/h).
    """

    def __init__(self, *, charger, tick_seconds: float, meter_noise: float = 0.0, seed: int | None = None,
                 time_fn=time.time, sleep_fn=time.sleep) -> None:
        self.charger = charger
        self.power_kw = charger.power_kw  # nominal speed (km/h); meter_for compares it with the profile
        self.tick_seconds = tick_seconds  # one segment at the nominal speed: pacing and display only
        self.meter_noise = meter_noise
        self.time_fn = time_fn
        self.sleep_fn = sleep_fn
        self._rng = random.Random(seed)
        self.session_id: str | None = None
        self.cumulative_mwh = 0  # cumulative SEGMENTS (name shared with KwhMeter for the agent)
        self.sequence = 0
        self.gain = 0.0
        self._t_last = 0.0
        self._raw = 0.0  # true segments since the session start, up to _t_last (before gain)

    def start_session(self, session_id: str | None = None) -> str:
        """The vehicle enters the tolled road now: the odometer starts at zero."""
        self.session_id = session_id or uuid.uuid4().hex
        self.cumulative_mwh = 0
        self.sequence = 0
        self._t_last = self.time_fn()
        self._raw = 0.0
        self.gain = self._rng.uniform(-self.meter_noise, self.meter_noise) if self.meter_noise else 0.0
        return self.session_id

    def odometer(self, t: float) -> float:
        """Segments this counter has measured by time t (its gain applied)."""
        if t > self._t_last:
            self._raw += self.charger.energy_units(self._t_last, t)
            self._t_last = t
        return self._raw * (1.0 + self.gain)

    def tick(self, *, elapsed_seconds: float | None = None) -> SensorEvent:
        if elapsed_seconds is not None:
            raise ValueError("a segment counter ticks at segment boundaries, not after a given time")
        if self.session_id is None:
            self.start_session()
        now = self.time_fn()
        count = math.floor(self.odometer(now))
        if count <= self.cumulative_mwh:
            # Wait for the vehicle to cross the next boundary.
            raw_needed = (self.cumulative_mwh + 1) / (1.0 + self.gain) - self._raw
            t_cross = self.charger.time_for_units(self._t_last, raw_needed)
            if t_cross > now:
                self.sleep_fn(t_cross - now)
            now = max(self.time_fn(), t_cross)
            # At or after the crossing by construction; max() only absorbs float rounding.
            count = max(math.floor(self.odometer(now)), self.cumulative_mwh + 1)
        delta = count - self.cumulative_mwh
        self.cumulative_mwh = count
        self.sequence += 1
        return SensorEvent(
            session_id=self.session_id,
            sequence=self.sequence,
            energy_mwh=delta,
            cumulative_mwh=count,
            timestamp=int(now),
            t0_ns=int(now * 1e9),
            t0_mono_ns=time.monotonic_ns(),
        )

    def stream(self, ticks: int | None = None, *, realtime: bool = False) -> Iterator[SensorEvent]:
        """Yield one event per boundary crossing (`tick()` itself waits for it)."""
        emitted = 0
        while ticks is None or emitted < ticks:
            yield self.tick()
            emitted += 1
