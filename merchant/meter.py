"""The merchant's own meter (v3 F3-F/G/H).

Hard rule (author, F3-F): the merchant's reading is computed ONLY from its own copy
of the charger model (profile), its own gain error and its own clock. Nothing in a
countersign request feeds it: not the device's units, not its timestamps, not a
session start. The request only names WHICH session to read (sessionId, channel).

Session start (F3-H): the merchant starts a session itself, on its own clock, the
first time it is asked about a new sessionId — minus one nominal tick, because the
device's first reading already covers one tick of charging. A gateway cannot move
it earlier (the merchant has not heard of the session yet) and has no field to
supply it; delaying the first request only shrinks the merchant's reading, which
makes the merchant refuse, never overpay.
"""

from __future__ import annotations

import math
import random
import threading
from dataclasses import dataclass
from typing import Callable

from shared.profiles import ServiceProfile


@dataclass
class _Session:
    start: float
    t_last: float
    exact_units: float
    gain: float


class MerchantMeter:
    def __init__(self, profile: ServiceProfile, *, clock: Callable[[], float], seed: int | None = None) -> None:
        self.profile = profile
        self.charger = profile.charger()
        self._clock = clock
        self._rng = random.Random(seed)
        self._sessions: dict[tuple[str, str], _Session] = {}
        self._lock = threading.Lock()
        # v3.1 G4 P3 "attestor agrees": the service on a channel REALLY runs at factor x the
        # profile's nominal rate (the vehicle drives 160 km/h, the edge server serves 2 req/s).
        # Set only through the rate switch (MERCHANT_RATE_SWITCH=1, never on the Pi instances).
        self._factors: dict[str, float] = {}

    def set_factor(self, channel: str, factor: float) -> None:
        with self._lock:
            self._factors[channel.lower()] = float(factor)

    def reading(self, channel: str, session_id: str, not_before: float | None = None, *, exact: bool = False) -> float:
        """Cumulative units this meter has measured for the session, as of now (own clock).

        `not_before` is the merchant's OWN clock time of its last countersign on this
        channel: a new session cannot start before it, because sessions on one charger
        do not overlap. Without it, a new session every voucher would get a fresh
        one-tick window each time (docs/ai_errors.md #15)."""
        now = self._clock()
        key = (channel.lower(), session_id)
        with self._lock:
            s = self._sessions.get(key)
            if s is None:
                noise = self.profile.simulator.meter_noise
                # one tick of the ACTUAL service: at factor x the nominal rate a tick is 1/factor as long
                # (rate switch only; factor 1 = unchanged). Without it an agreeing attestor at 2 req/s
                # would read 4 requests against the device's first 1 and refuse (P3 sizing, ai_errors #45).
                start = now - self.profile.simulator.tick_seconds / self._factors.get(key[0], 1.0)
                if not_before is not None:
                    start = max(start, min(not_before, now))
                s = _Session(start=start, t_last=start, exact_units=0.0,
                             gain=self._rng.uniform(-noise, noise) if noise else 0.0)
                self._sessions[key] = s
            if now > s.t_last:
                s.exact_units += (self.charger.energy_units(s.t_last, now) * (1.0 + s.gain)
                                  * self._factors.get(key[0], 1.0))
                s.t_last = now
            if self.profile.counter and not exact:
                # v3.1 G1: a counter (toll operator's segment count) reports whole units. The
                # attestor's channel comparison uses exact=True and floors the CHANNEL total
                # (flooring per session lost up to 1 unit per session; ai_errors #46).
                return float(math.floor(s.exact_units))
            return s.exact_units

    def session_start(self, channel: str, session_id: str) -> float | None:
        with self._lock:
            s = self._sessions.get((channel.lower(), session_id))
            return s.start if s else None
