"""Service plausibility policy (v3, F2): the gateway checks the service, not only signatures.

Before v3 the gateway saw only the `serviceRef` hash, so it would relay any
correctly signed voucher, including a stolen Pi's voucher for the whole deposit.
Now the device also sends the plaintext service fields, and the gateway:

1. recomputes `serviceRef` from them                          -> `serviceRef_mismatch`
2. checks `cumulativeAmount` = baseline + price(units) (±1 wei) -> `amount_mismatch`
3. bounds the channel's billing by the physical rate (token bucket) -> `implausible_rate`
4. (if the profile has one) enforces a per-window budget        -> `budget_exceeded`

A rejection is HTTP 422 with the code, and no transaction is sent.

Rate limit, as approved by the author (docs/decisions.md, F2-B):
* **Per channel, not per session.** A token bucket per channel: it starts with
  `slack_s` of max-rate energy, refills at the physical maximum rate and is capped
  at `burst_capacity_s` (30 s for ev_charging), so neither a new session per
  voucher nor a long idle period can buy a burst.
* **Elapsed = min(device delta, gateway delta).** The device's timestamps are
  its own claim (a stolen Pi can forge them); the gateway's receive time (t2) is
  not. Taking the smaller of the two means neither clock alone can stretch the
  allowance.
The limit itself is derived from the profile's simulator parameters
(`ServiceProfile.max_units_per_second`, `slack_s`).

State lives in memory, per gateway process. Losing it (a restart) only makes the
check stricter: the next voucher is treated as the channel's first.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Optional

from eth_utils import to_checksum_address

from shared.profiles import ServiceProfile

AMOUNT_TOLERANCE_WEI = 1  # spec F2: "± 1 unit for rounding"; prices are floored per voucher

SERVICE_MISSING = "service_missing"
PROFILE_MISMATCH = "profile_mismatch"
SERVICE_REF_MISMATCH = "serviceRef_mismatch"
AMOUNT_MISMATCH = "amount_mismatch"
IMPLAUSIBLE_RATE = "implausible_rate"
BUDGET_EXCEEDED = "budget_exceeded"
STALE_NONCE = "stale_nonce"
EXCEEDS_DEPOSIT = "exceeds_deposit"

REQUIRED_FIELDS = ("sessionId", "cumulativeUnits", "timestamp")

PRIME_TTL_S = 60.0
"""How long a `paid` read by GET /channel may stand in for the first-sight RPC.
`paid` only rises (settlements); an older value is lower and only makes the rate
check stricter, never looser."""


class PolicyRejected(Exception):
    """A voucher that is correctly signed but implausible. HTTP 422, no transaction."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = f"{code}: {reason}"


@dataclass
class _Channel:
    first_gw: float  # gateway receive time of the first accepted voucher
    first_dev_ts: int  # that voucher's device timestamp
    paid_first: int  # on-chain `paid` when the gateway first saw the channel
    last_nonce: int
    last_amount: int
    last_service_ref: bytes
    session_id: str
    session_baseline: int  # cumulativeAmount - price(units) for this session
    session_units: int
    tokens: Fraction  # token bucket, in units: what the channel may still bill now
    credited_s: Fraction  # elapsed time already turned into tokens (cumulative clock)
    window: deque[tuple[float, int]] = field(default_factory=deque)


@dataclass(frozen=True)
class Admission:
    resubmission: bool
    elapsed_s: float
    billed_wei: int
    allowed_wei: int
    # v3 F3: the state change this voucher makes, applied by `commit()` only after
    # the merchant countersigned. None for a resubmission (no change).
    apply: Optional[Callable[[], None]] = field(default=None, repr=False, compare=False)


class ServicePolicy:
    def __init__(self, profile: ServiceProfile, paid_of: Callable[[str], int]) -> None:
        self.profile = profile
        self._paid_of = paid_of
        self._channels: dict[str, _Channel] = {}
        self._primed: dict[str, tuple[int, float]] = {}
        self._deposits: dict[str, int] = {}
        self._lock = threading.Lock()

    def note_deposit(self, channel: str, deposit: int) -> None:
        """v3.1: remember a channel's deposit (immutable after open()), recorded by every
        `Relayer.channel_state` read, i.e. GET /channel and the first-sight `paid` RPC. No
        RPC of its own, so no voucher waits on it (docs/ai_errors.md #16)."""
        with self._lock:
            self._deposits[to_checksum_address(channel)] = int(deposit)

    def deposit(self, channel: str) -> int | None:
        with self._lock:
            return self._deposits.get(to_checksum_address(channel))

    def prime(self, channel: str, paid: int) -> None:
        """Remember a `paid` the gateway just read (GET /channel, which every device
        calls before its first voucher to resume). The channel's first voucher then
        needs no RPC of its own. Found in the F3 Pi smoke test: that RPC (~0.3 s)
        delayed only the FIRST request to the merchant, so the merchant's session
        window started late and an honest device looked over-reporting."""
        with self._lock:
            self._primed[to_checksum_address(channel)] = (int(paid), time.monotonic())
    def admit(
        self,
        voucher: Any,
        service: dict[str, Any] | None,
        profile_id: str | None,
        t_gw: float,
        *,
        commit: bool = True,
    ) -> Admission:
        """Check one voucher and, if it passes, record it. Raises `PolicyRejected`.

        With `commit=False` (v3 F3) nothing is recorded yet: the gateway first asks the
        merchant to countersign, and calls `commit(admission)` only if it did. A voucher
        the merchant refuses must not become the channel's latest, or the last good
        voucher could no longer be closed with (`stale_nonce`)."""
        p = self.profile
        if profile_id != p.id:
            raise PolicyRejected(PROFILE_MISMATCH, f"gateway serves {p.id!r}, voucher says {profile_id!r}")
        if not service or any(k not in service for k in REQUIRED_FIELDS):
            raise PolicyRejected(SERVICE_MISSING, f"plaintext service fields required: {', '.join(REQUIRED_FIELDS)}")
        try:
            units = int(service["cumulativeUnits"])
            dev_ts = int(service["timestamp"])
            session = str(service["sessionId"])
            ref = p.service_ref(service)
        except (ValueError, TypeError) as exc:
            raise PolicyRejected(SERVICE_REF_MISMATCH, f"service fields do not hash: {exc}") from exc
        if ref != bytes(voucher.serviceRef):
            raise PolicyRejected(SERVICE_REF_MISMATCH, "serviceRef does not match the plaintext service fields")

        channel = to_checksum_address(voucher.channel)
        amount = int(voucher.cumulativeAmount)
        with self._lock:
            known = channel in self._channels
            primed = self._primed.get(channel)
        # One RPC per channel, outside the lock; never per voucher; none at all if
        # GET /channel just read `paid`.
        if known:
            paid_first = None
        elif primed is not None and time.monotonic() - primed[1] <= PRIME_TTL_S:
            paid_first = primed[0]
        else:
            paid_first = int(self._paid_of(channel))

        with self._lock:
            st = self._channels.get(channel)
            if st is not None:
                if voucher.nonce == st.last_nonce:
                    if amount == st.last_amount and bytes(voucher.serviceRef) == st.last_service_ref:
                        # The same voucher again, e.g. the held last voucher sent with close=True.
                        return Admission(True, 0.0, amount - st.paid_first, amount - st.paid_first)
                    raise PolicyRejected(STALE_NONCE, f"nonce {voucher.nonce} already accepted with other content")
                if voucher.nonce < st.last_nonce:
                    raise PolicyRejected(STALE_NONCE, f"nonce {voucher.nonce} <= accepted {st.last_nonce}")
                paid_first = st.paid_first

            assert paid_first is not None
            priced = p.amount(units)

            # --- 0. the deposit caps the channel (v3.1; contract: cumulativeAmount <= deposit) ---
            # Checked here, before the merchant / edge server is asked, so a held voucher the
            # contract could never pay is refused on the hold path too, not only at close().
            # The deposit is known after any channel_state read (GET /channel or the
            # first-sight paid RPC); unknown only where a test replaced `_paid_of`.
            deposit = self._deposits.get(channel)
            if deposit is not None and amount > deposit:
                raise PolicyRejected(EXCEEDS_DEPOSIT, f"cumulativeAmount {amount} exceeds the deposit {deposit}")

            # --- 2. amount = baseline + price(units) ---------------------------
            if st is not None and session == st.session_id:
                if units < st.session_units:
                    raise PolicyRejected(AMOUNT_MISMATCH, "cumulative units went backwards within the session")
                expected = st.session_baseline + priced
                if abs(amount - expected) > AMOUNT_TOLERANCE_WEI:
                    raise PolicyRejected(
                        AMOUNT_MISMATCH, f"cumulativeAmount {amount} != baseline + price(units) = {expected}"
                    )
                baseline = st.session_baseline
            else:
                # A new session starts from what the channel already owes: no lower
                # than what was paid when the gateway first saw it, no higher than the
                # last amount the gateway accepted. It can never start ahead.
                baseline = amount - priced
                hi = st.last_amount if st is not None else paid_first
                if not paid_first - AMOUNT_TOLERANCE_WEI <= baseline <= hi + AMOUNT_TOLERANCE_WEI:
                    raise PolicyRejected(
                        AMOUNT_MISMATCH,
                        f"session baseline {baseline} outside [{paid_first}, {hi}] (amount {amount}, price {priced})",
                    )

            # --- 3. channel-level rate: token bucket on min(device, gateway) time ----
            # The bucket starts with `slack_s` of max-rate energy (one tick + timing
            # slack), refills at the physical maximum rate and holds at most
            # `burst_capacity_s` of it, so an idle channel cannot save up an hour and
            # spend it at once. Refill uses CUMULATIVE spans since first sight,
            # min(device span, gateway span), credited only once: per-voucher deltas
            # would lose time on whole-second device timestamps (1 s + 3 s = 3 s by
            # min) and slowly starve an honest device at the maximum rate.
            rate = Fraction(p.max_units_per_second)
            capacity = rate * Fraction(p.burst_capacity_s)
            if st is None:
                span = Fraction(0)
                tokens = rate * Fraction(p.slack_s)
            else:
                elapsed_gw = Fraction(max(t_gw - st.first_gw, 0.0))
                elapsed_dev = Fraction(max(dev_ts - st.first_dev_ts, 0))
                span = max(min(elapsed_gw, elapsed_dev), st.credited_s)
                tokens = min(capacity, st.tokens + rate * (span - st.credited_s))
            prev_amount = st.last_amount if st is not None else paid_first
            delta = amount - prev_amount
            cost = Fraction(delta * p.price_per_units, p.price_wei)  # wei -> units
            one_wei = Fraction(p.price_per_units, p.price_wei)
            elapsed = float(span)
            billed = amount - paid_first
            allowed = prev_amount - paid_first + p.amount(int(tokens)) + AMOUNT_TOLERANCE_WEI
            if cost > tokens + one_wei:
                raise PolicyRejected(
                    IMPLAUSIBLE_RATE,
                    f"voucher bills {float(cost):.0f} {p.unit} but the channel has {float(tokens):.0f} {p.unit} "
                    f"of allowance (max {p.max_units_per_second:.1f} {p.unit}/s, burst cap "
                    f"{p.burst_capacity_s:g} s, {elapsed:.3f} s since first seen)",
                )
            tokens_after = max(tokens - cost, Fraction(0))

            # --- 4. optional budget per window, gateway clock ----------------------
            window = st.window if st is not None else deque()
            if p.window is not None:
                while window and window[0][0] <= t_gw - p.window.window_s:
                    window.popleft()
                spent = sum(d for _, d in window)
                if spent + delta > p.window.max_wei:
                    raise PolicyRejected(
                        BUDGET_EXCEEDED,
                        f"{spent} + {delta} wei in {p.window.window_s:g} s exceeds {p.window.max_wei} wei",
                    )

            # --- accepted: record (now, or on commit) ----------------------------------
            nonce, ref = voucher.nonce, bytes(voucher.serviceRef)
            prior_nonce = st.last_nonce if st is not None else None

            def apply() -> None:
                # Runs under self._lock. Re-checks that nothing else was recorded for
                # this channel in between (a concurrent voucher on the same channel).
                cur = self._channels.get(channel)
                if (cur.last_nonce if cur is not None else None) != prior_nonce:
                    raise PolicyRejected(STALE_NONCE, f"channel advanced while nonce {nonce} awaited the merchant")
                if p.window is not None:
                    window.append((t_gw, delta))
                if cur is None:
                    self._channels[channel] = _Channel(
                        first_gw=t_gw, first_dev_ts=dev_ts, paid_first=paid_first,
                        last_nonce=nonce, last_amount=amount,
                        last_service_ref=ref, session_id=session,
                        session_baseline=baseline, session_units=units, window=window,
                        tokens=tokens_after, credited_s=span,
                    )
                else:
                    cur.last_nonce, cur.last_amount, cur.last_service_ref = nonce, amount, ref
                    cur.session_id, cur.session_baseline, cur.session_units = session, baseline, units
                    cur.tokens, cur.credited_s = tokens_after, span

            if commit:
                apply()
                return Admission(False, elapsed, billed, allowed)
            return Admission(False, elapsed, billed, allowed, apply=apply)

    def commit(self, admission: Admission) -> None:
        """Record a voucher admitted with `commit=False` (after the merchant signed)."""
        if admission.apply is None:
            return
        with self._lock:
            admission.apply()
