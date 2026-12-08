"""Shared charger model (v3, F3-F): the physical truth both meters measure.

Before F3 the ±5% power variation was drawn from the device meter's private RNG,
so no second meter could measure "the same" energy. Now the true power is a
deterministic function of wall time and a charger seed that both sides hold in
their OWN copy of the profile:

    P(t) = power_kw × (1 + jitter × u(seed, floor(t / bucket_s))),  u ∈ [-1, 1]

piecewise constant per `bucket_s` (100 ms). Each meter integrates P over its own
time window, on its own clock (chrony keeps the clocks together), and applies
its own fixed gain error. Nothing in a voucher request feeds the merchant's
reading: the merchant only ever evaluates this model at its own clock times.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

SECONDS_PER_HOUR = 3600
_U64 = float(2**64 - 1)


@dataclass(frozen=True)
class ChargerModel:
    seed: str
    power_kw: float
    jitter: float
    bucket_s: float = 0.1
    units_per_kwh: int = 1_000_000

    def _u(self, bucket: int) -> float:
        """Deterministic uniform value in [-1, 1] for one time bucket."""
        h = hashlib.blake2b(f"{self.seed}|{bucket}".encode(), digest_size=8).digest()
        return 2.0 * (int.from_bytes(h, "big") / _U64) - 1.0

    def power_kw_at(self, t: float) -> float:
        return self.power_kw * (1.0 + self.jitter * self._u(math.floor(t / self.bucket_s)))

    def energy_units(self, t_a: float, t_b: float) -> float:
        """True energy delivered over [t_a, t_b] (wall seconds), in base units."""
        if t_b <= t_a:
            return 0.0
        bs = self.bucket_s
        total_kws = 0.0  # kW·s
        b = math.floor(t_a / bs)
        last = math.floor(t_b / bs)
        while b <= last:
            lo = max(t_a, b * bs)
            hi = min(t_b, (b + 1) * bs)
            if hi > lo:
                total_kws += self.power_kw * (1.0 + self.jitter * self._u(b)) * (hi - lo)
            b += 1
        return total_kws / SECONDS_PER_HOUR * self.units_per_kwh

    def time_for_units(self, t_a: float, units: float) -> float:
        """Earliest t >= t_a with energy_units(t_a, t) >= units (v3.1 G1: when a simulated
        odometer crosses the next segment boundary). Walks the buckets forward."""
        if units <= 0:
            return t_a
        bs = self.bucket_s
        per_s = self.units_per_kwh / SECONDS_PER_HOUR
        need = units
        b = math.floor(t_a / bs)
        while True:
            lo = max(t_a, b * bs)
            hi = (b + 1) * bs
            rate = self.power_kw * (1.0 + self.jitter * self._u(b)) * per_s  # units per second
            if hi > lo:
                got = rate * (hi - lo)
                if got >= need:
                    return lo + need / rate
                need -= got
            b += 1
