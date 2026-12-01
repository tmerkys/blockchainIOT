# Design decisions — prototype v3

Decisions taken while implementing `docs/prototype_v3_spec.md`, with the reason for each.
Newest phase last.

## Process (2026-11-30)

- **No legacy modes in the code.** Results v1/v2 stay reproducible from the git tags
  `results-v1` / `results-v2` (the contract, scripts and data at those tags are untouched).
  Note: `main`'s HEAD is `Revert "Merge branch 'develop'"`, so the tags, not `main`, are the
  reference. The spec's `--legacy-merchant` flag (F3) will therefore not be built.
- **`demo/` deleted** (author's decision: not part of the measurements). This also removes the
  only place that needed the merchant key on the gateway PC by design (its collusion demo).

## F1 — separate payout address

1. **Consent design: the merchant's EIP-712 signature over
   `OpenTerms(device, gateway, merchant, payout, deadline)`, checked in `open()`.** This is the spec's
   recommended option. `chainId` and `verifyingContract` are not struct fields: they are bound
   by the EIP-712 domain separator, the same way as for vouchers, which is equivalent and
   standard. Tests: `test_consentFromAnotherChainReverts`, `test_consentForAnotherDeploymentReverts`.
   - *Simpler alternative considered and rejected:* no on-chain consent, and the merchant
     service refuses to countersign vouchers on a channel with a foreign `payout`. That
     blocks the attack too, but only while the merchant software behaves. The contract check
     holds regardless of off-chain code, which is the same standard as H2.
   - *Alternative rejected:* the payout wallet itself signs the consent. Stronger against a
     stolen merchant key, but the "cold" wallet would then have to sign every channel opening,
     so it would not stay cold.
2. **OpenTerms has a `deadline`; `open()` rejects it once `block.timestamp > deadline`**
   (inclusive, the same rule as vouchers). *Revised 2026-11-30 at the author's request.* The first
   F1 version had no deadline, reasoning that reuse only pays the consented `payout` and so gains
   the reuser nothing. That missed payout rotation: if the merchant moves to a new payout because
   the old wallet is lost or compromised, a consent without a deadline would let channels keep
   opening to the old one forever. The deadline is part of the signed struct, so it cannot be
   extended (`test_extendingTheDeadlineBreaksTheConsent`). There is still no nonce: within its
   validity window a consent can open several channels, which is harmless for the reason above.
   Cost: +481 gas on `open()` only (`docs/measurements.md`).
   - Scripts sign with deadline = latest block timestamp + `--consent-ttl` (default 3600 s), in
     chain time because the contract compares against `block.timestamp`. A pre-signed consent
     carries its own `MERCHANT_OPEN_CONSENT_DEADLINE`.
3. **`payout ≠ merchant` is not enforced on-chain.** The contract enforces only `payout ≠ 0`, as
   the spec asks. A merchant may consent to anything. The experiment scripts
   (`scripts/m2_setup.py`) refuse a payout equal to any signer or the funder, because that would
   recreate v2's exposure.
4. **Storage layout: `payout` is the last field, packed with `closed` in one slot.** `settle()`
   already reads that slot, so paying `payout` costs no extra storage read (+668 gas per settle,
   see `docs/measurements.md`). Getter indices 0–7 are unchanged and `payout` is index 8, so
   positional readers (`ch[4]`, `ch[5]`, `ch[6]`) keep working.
5. **Events:** `ChannelOpened`, `Settled` and `ChannelClosed` each gain a non-indexed `payout`.
   Their topic hashes change. The only off-chain decoder of `Settled` is `scripts/e2e_m1.py`, and
   its fallback ABI was updated.
6. **Where the consent comes from (until F3).** `scripts/m2_setup.py` uses
   `MERCHANT_OPEN_CONSENT` + `MERCHANT_ADDRESS` if they are set (signed elsewhere, so the key
   need not be on the PC). Otherwise it signs with `MERCHANT_PRIVATE_KEY`. F3 moves the merchant
   key off the device; producing consent then becomes a merchant-service job.
7. **Simulators are version-aware.** `experiments/costs.py` and `throughput.py` read `open()`'s
   arity from the compiled ABI. On-chain controls are keyed by contract version, and v3 has none
   until E1 records real transactions, so a v3 simulation is never "validated" against v2
   numbers. `throughput.py`'s single-signature baseline keeps the v2 interface.
8. **Not changed:** the `Voucher` struct and its typehash (spec B.3), the domain name/version
   (`MagisVoucher`/`1`; a new deployment address already separates v2 from v3 signatures), and
   `contracts/test/baseline/SingleSigChannel.sol`.

## E1 — on-chain gas check (planned)

- `experiments/e1_onchain.py`: deploy + 6 calls covering every v2 control in `experiments/costs.py`
  (open_first, open, settle_first_newmerchant, settle, close_after_settles, close_only). Deposits are
  10 wei and payments 1–3 wei, so the cost is gas only. The scenario is the same as `costs.py`
  (gateway sends and funds). The device key is a throwaway in memory, since E1 measures gas, not the
  Pi. Without `--yes` the script only does a preflight and cost estimate.
- Its measured values become `MEASURED_BY_VERSION["v3"]` in `experiments/costs.py`, after which
  the v3 `eth_simulateV1` mainnet numbers count as validated.

## E2 — latency ablation: V0 must be re-measured (author's decision, 2026-11-30)

- **V0 (legacy v2) is re-measured, not taken from results-v2.** It runs from a checkout of the
  `results-v2` tag (`e0c98cc`) on the **same day and the same RPC node** as V1–V3, with the same
  controlled conditions (WiFi powersave off, `performance` governor, chrony checked), n = 30.
  The v2 contract is redeployed from that checkout for it. Its CSV gets its own prefix and is never
  pooled with results-v2 data.
- Why: the RPC node alone moved latency by about 120 ms in session v2-1 (Alchemy vs a same-day
  publicnode control, K = 1; `docs/measurements.md`, sessions v2-1 and v2-4). That is larger than
  the effect E2 is looking for (+20–40 ms predicted), so old data from another day or node would
  confound the comparison.
- Practical: the Pi must run the v2 device code for V0 and the v3 code for V1–V3. Order the runs
  V0, V1, V2, V3, V0' (a short V0 repeat at the end) so any drift during the day shows up.
- The worktree check (see `docs/measurements.md`, "Reproducibility check") showed the tag builds
  only with `contracts/lib` copied in. The V0 checkout must use the same forge-std 1.16.2 /
  OpenZeppelin 5.7.0.

## F2 — service profile and plausibility check (ev_charging only)

Approved by the author on 2026-11-30: A, C and E as proposed, B and D with changes. The four spec
mismatches that made a proposal necessary: the simulator's ±5% jitter vs the spec's ≤ 0.0278 kWh per
tick; whole-second `serviceRef` timestamps; channel mode sending only the last voucher; and no-gap
load runs billing a nominal 2 s per tick.

- **Profiles** live in `config/service_profiles.json`, loaded by `shared/profiles.py`. The device prices
  and hashes from a profile and the gateway checks against the same file. There are two profiles:
  `ev_charging` (default price 1.4e14 wei/kWh) and `ev_charging_scaled` (1.4e12, the load runs' price).
- **A — limit derived, not hard-coded.** `max_units_per_second = power_kw × (1 + jitter) × 10⁶ / 3600`
  from the profile's `simulator` block (ev_charging: 52.5 kW → 14,583.3 mWh/s), and
  `slack_s = tick_seconds + timing_slack_s` (2 + 1 s). The first voucher already carries one tick of
  energy that was delivered before the gateway could see anything, and the extra 1 s absorbs
  whole-second timestamps and network jitter. Test: `test_ev_charging_limit_is_derived_from_the_simulator_jitter`.
- **B — gateway clock, per channel (author's change).** Billed since the gateway first saw the channel
  ≤ max rate × (min(device Δ, gateway Δ) + slack). Device Δ comes from the `serviceRef` timestamps and
  gateway Δ from the gateway's own receive time t2, so a forged device clock cannot stretch the
  allowance. The limit is per channel, so a new session per voucher does not reset it. Tests:
  `test_forged_far_apart_timestamps_are_rejected`, `test_new_session_per_voucher_burst_is_rejected`
  (both confirmed to fail when the rule is weakened).
  - "Billed" is `cumulativeAmount − paid`, with `paid` read from the contract when the gateway first
    sees the channel. That is one RPC per channel, never per voucher. Using the device's own baseline
    would let a lying device hide billing in it.
  - A session's baseline (`cumulativeAmount − price(units)`) must lie between that first-seen `paid`
    and the last amount the gateway accepted, so a session cannot start ahead of the channel.
  - **Fixed (2026-12-01): idle allowance is capped by a token bucket.** The first F2 version allowed
    `max rate × (elapsed + slack)` in total, so a channel first seen an hour ago could bill an hour's
    worth at once. Now each channel has a bucket that starts with `slack_s` of max-rate energy, refills
    at the physical maximum rate and is capped at `burst_capacity_s` (profile setting, 30 s for both
    ev profiles, derived like A as 30 s × `max_units_per_second`). Refill uses the cumulative
    min(device span, gateway span) since first sight, credited once. Per-voucher deltas would lose up
    to 1 s per tick on whole-second timestamps and starve an honest device at the maximum rate.
    Tests: `test_idle_then_burst_is_rejected`,
    `test_burst_just_over_the_cap_is_rejected_and_just_under_is_accepted` (both fail with the cap
    removed), `test_honest_max_rate_charging_after_long_idle_is_accepted`,
    `test_honest_new_session_after_idle_is_accepted`. `max_amount_per_window` stays available as a
    separate budget (null for ev_charging).
  - Policy state is in gateway memory. A restart makes the check stricter (the next voucher counts as
    the channel's first), so held, unsettled vouchers from before a restart will be rejected.
- **C — hold path.** `POST /voucher` with `hold: true`: the gateway verifies the device signature, runs
  the policy and keeps the voucher as the channel's latest, with no gateway signature and no
  transaction. `device/run_channel.py` now holds every voucher by default (`--no-hold` restores v2). The
  final `close` resends the last held voucher, which the policy treats as a resubmission. For E3, the v2
  per-voucher baseline is signing only, because v2 sent nothing per tick.
- **D — no-gap runs stay monotonic (author's change).** In v3 the meter (`clock="wall"`) bills the real
  time since the previous tick. It accumulates the exact energy and floors it, so the rounding remainder
  carries forward, and it bills at least 1 unit per tick. Profiles must price at ≥ 1 wei per unit
  (checked when the profile loads), so every voucher raises `cumulativeAmount` by ≥ 1 wei. The v2
  `nominal` mode is unchanged. Tests: `test_no_gap_run_never_stalls_cumulative_amount` (confirmed to
  fail without the 1-unit floor) and `test_remainder_is_carried_not_lost_or_inflated`.
  Consequence: in wall mode the energy per tick depends on timing, so a seed no longer fixes the
  amounts exactly.
- **E — profile id everywhere.** The device takes its price from `SERVICE_PROFILE`; a
  `PRICE_WEI_PER_KWH` that disagrees is refused at startup instead of producing a CSV of
  `amount_mismatch` rows. `profile` is a column in runner, concurrency and E1 CSVs (`n/a` for E1, which
  has no service). The gateway accepts only its own `GATEWAY_SERVICE_PROFILE`, so a device cannot pick
  a more permissive profile.
- **Reason codes** (HTTP 422, no transaction): `serviceRef_mismatch`, `amount_mismatch`,
  `implausible_rate`, `budget_exceeded` (the spec's four), plus `service_missing`,
  `profile_mismatch` and `stale_nonce` (same nonce resent with different content), which the gateway
  needs to keep its state consistent.
- **Order of checks:** device signature first, then the policy. Unsigned requests therefore cannot
  trigger the `paid` RPC or touch policy state, and a rejected voucher never changes state.
- **E5 switch:** `GATEWAY_POLICY=0` turns the policy off (`from_env` default is on; a bare
  `RelayerConfig()` keeps it off so the pre-F2 unit tests are unchanged).
