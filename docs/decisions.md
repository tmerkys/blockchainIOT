# Design decisions — prototype v3

Decisions taken while implementing prototypes v3 and v3.1 (results in `docs/report_v3.md` and `docs/report_v3_1.md`), with the reason for each.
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
  `results-v2` tag (`c19`) on the **same day and the same RPC node** as V1–V3, with the same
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
- **False `meter_mismatch` rate, especially on each session's FIRST voucher (author, 2026-12-01).**
  Record, for V1–V3, how many honest vouchers the merchant refused as `meter_mismatch`, under BOTH
  WiFi settings: power saving on (the default) and off (controlled). Report two rates per condition:
  first voucher of a session, and all later vouchers. Why: #16 showed the merchant's window is
  anchored at a session's first request, so a one-off delay on that request alone (an RPC, a TLS
  handshake, WiFi waking from power save, with 187–518 ms spikes in the study's data) looks like an
  over-report, while later delays mostly cancel out. How:
  - each `run_batch` batch is one session, so its `run == 1` row is the session's first voucher;
  - refused rows carry the refusal code in `reject_code` (added in F5);
  - a false refusal is an honest run with `status = refused` and `reject_code = meter_mismatch`.

  Report the 0.25 s timing allowance's false-refusal rate next to the latency numbers. If the
  first-voucher rate with power saving on is material, that is a finding about the allowance, not
  noise to drop.

- **Latency with and without receipt verification (author, 2026-12-01).** Report both
  `latency_ms` (t4 − t0, unchanged definition, comparable with v1/v2) **and**
  `latency_ms + t_receipt_verify_ms` (when the device actually KNOWS the tick is confirmed). Smoke test
  v3-S3 measured verification at ≈ 19.7 ms on the Pi, 40% of a 50 ms hold round trip, because neither
  machine has `coincurve` and `eth_account` falls back to pure-Python secp256k1.
- **coincurve: NOT installed for E2 (author's decision, 2026-12-01).** Every device signature and
  verification measured so far is **pure-Python ECDSA**: all v1/v2 `signing_ms`, the M7 CPU proxy,
  the smoke tests, and the ≈ 19.7 ms `t_receipt_verify_ms` of v3-S3. Gateway- and merchant-side
  signing are pure-Python too (neither venv has coincurve). Keeping it that way keeps V0–V3
  comparable with each other and with the published numbers. The paper must say so wherever signing or
  verification time is reported, because with a C backend these costs would be far smaller.
- **Optional final variant "V3 + coincurve" (sensitivity result, run LAST).** Same code and conditions
  as V3, but the device runs from a **separate venv** on the Pi (`~/iotpay/venv-coincurve`, coincurve
  installed there only), so the main venv used for V0–V3 never changes. Optionally the gateway and
  merchant get their own coincurve venvs as well, recorded per run. Reported as a sensitivity result
  next to V3, never pooled with it: it shows how much of the signing/verification cost is the
  pure-Python backend.

## E4 — security attacks: over-report sweep (author, 2026-12-01)

- **Over-report sweep.** For each size **+0.5, +1, +2, +5, +8, +15, +30, +100 %** of the device's own
  meter reading, send one otherwise valid, device-signed voucher claiming that much more energy, and
  record which layer rejects it: **gateway** (`implausible_rate`, F2 token bucket), **merchant**
  (`meter_mismatch`, F3 meter), or **none** (accepted). Also record the cumulative energy at the time,
  because the merchant's absolute allowance (≈ 3.66 Wh) dominates early in a session (smoke test v3-S2,
  #18): repeat each size at two points, early (≈ 3rd voucher) and late (≈ 50th voucher).
  - Expected from the design, to be checked, not assumed: sizes within 1.1% + 3.66 Wh are accepted
    (the documented residual); larger ones are refused by the merchant until they exceed what the
    token bucket holds, after which the gateway refuses first.
  - Every voucher goes on the **hold path**, so an accepted over-report sends no transaction.
- **Run locally first** (anvil + local merchant service; the full sweep, both points, several
  repetitions). **Live on Base Sepolia only for 2–3 sizes**, chosen from the local result to straddle the
  boundaries: one just inside the residual, one refused by the merchant, one refused by the gateway.
  Hold path, so no settlement cost.
- Output: one CSV row per attempt (size, position early/late, cumulative energy, which layer refused,
  code, latency), plus a table in the report.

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

## F3 — merchant as a separate service with its own meter

Author's decisions F–J (2026-12-01), as implemented. Changes from my proposal are marked.

- **F — shared charger model, independent readings.** `shared/charger.py`: true power
  P(t) = power_kw × (1 + jitter × u(charger_seed, ⌊t / 0.1 s⌋)). The device meter (wall mode) and
  the merchant meter each integrate it over their own wall-clock window and apply their own gain
  error. **Author's hard rule:** the merchant's reading comes only from its own copy of the
  model/seed (its `config/service_profiles.json`) and its own clock (`merchant/meter.py`). The
  request only names which session to read. Tests: `test_device_over_reporting_is_refused_meter_mismatch`
  (fails with the comparison disabled) and `test_merchant_reading_ignores_everything_in_the_request`.
- **G — 0.5% per meter, 1.1% tolerance, cumulative session energy (author's change: cumulative,
  not per tick).** Each meter's gain is fixed per session, drawn from ±`meter_noise` (0.005). The
  merchant countersigns iff |units_device − units_merchant| ≤ `meter_tolerance` × units_merchant +
  `meter_timing_allowance_units`, where `meter_tolerance` = 2 × 0.005 × 1.1 = 1.1% (derived).
  F2's rate limit now includes the meter gain: max rate = power × (1 + jitter) × (1 + meter_noise).
  - **Timing allowance (my addition, needs the author's review).** The merchant's window runs from
    its first request to this request, the device's from its first t0 to this t0. They differ by the
    change in request latency, so a small absolute allowance is unavoidable. My first value was
    `timing_slack_s` (1 s ≈ 14.6 Wh). The F3 gateway test caught that it let a device over-claim
    ~30% on a session's first voucher. It is now `merchant_timing_allowance_s` = 0.25 s (≈ 3.66 Wh),
    a profile setting. Measured hold round trips were 36–62 ms (smoke test v3-S1), and the honest
    test with 20–200 ms latency variation passes, but a WiFi latency spike above ~0.25 s on an early
    voucher would be a false `meter_mismatch`. E2 will show whether 0.25 s holds.
  - **Residual (author asked for it to be logged).** An honest-looking device can systematically
    over-claim up to **1.1% of session energy plus 3.66 Wh per session** without the merchant
    refusing. At the ev_charging price (1.4e14 wei/kWh), 3.66 Wh = 5.1e11 wei. A device and gateway
    that **collude** can add up to the 2 s clock-skew window (the gateway delays the current request,
    which lengthens the merchant's window), i.e. ≤ (2 + 0.25) s × max rate ≈ 33 Wh per voucher in the
    worst case. That is paid to the merchant's payout, so it overcharges the funder; the gateway's
    F2 rate limit still bounds the total. **Corrected below (F3 follow-up): this is bounded once per
    channel, not per voucher, after a fix.**
- **H — the merchant starts sessions itself (author's change).** On the first countersign request for
  a new sessionId, the session starts at the merchant's own clock minus one nominal tick (the device's
  first reading covers one tick). Request models forbid extra fields, so a top-level `sessionStart` is
  rejected (422), and anything start-like inside `service` is ignored. Tests:
  `test_gateway_supplied_session_start_is_rejected_at_top_level` and
  `test_session_start_inside_service_fields_is_ignored`. A gateway that delays the first request
  moves the start later, which makes the merchant refuse
  (`test_a_delayed_first_request_only_makes_the_merchant_refuse`); it can cost a payment, never buy
  an over-signature. Clock check: |device t0 − merchant clock| ≤ 2 s (`clock_skew`). A resubmission
  (same nonce and content) returns the stored signature without a new reading or clock check, which
  channel-mode `close` needs.
- **I — flow Pi → gateway → merchant → chain.** The gateway asks `POST /countersign` for every voucher,
  held ones included, after the device signature and the F2 policy check. It records the voucher in
  its policy only after the merchant signed (two-phase; see `docs/ai_errors.md` #12). In service mode
  (`MERCHANT_URL`) the gateway refuses a device-supplied `sigMerchant` (`merchant_sig_from_device`).
  `RelayerConfig.from_env` refuses to start without `MERCHANT_URL` unless
  `GATEWAY_MERCHANT_MODE=device_supplied` is set explicitly, and a gateway with a bad env serves 503
  on every route instead of falling back. The merchant service answers only `MERCHANT_ALLOWED_IPS`
  (IPs/CIDRs; mTLS in F4). Deployment: `deploy/merchant.service` (User=merchant, hardened),
  `deploy/merchant.env.example`, `deploy/merchant-requirements.txt`, commands in
  `docs/merchant-deploy.md`. The device refuses to start if `MERCHANT_PRIVATE_KEY` is in its
  environment, and no device code reads it (static test).
  - The merchant has no chain access, so it accepts a channel's first baseline as claimed. The
    gateway's F2 policy checks that baseline against the contract's `paid`.
  - `POST /consent`: the merchant signs OpenTerms with its own payout (from config, never the
    request) and its own deadline (clock + TTL). `scripts/m2_setup.py` and `concurrency.py setup` use
    it and refuse a payout or contract that differs from what they expect.
- **J — lab scripts.**
  - `scripts/h2_live.py` **keeps the merchant key on the gateway PC on purpose**, to simulate
    gateway+merchant collusion. It reads the key from its own gitignored `.env.attack-sim`, says so in
    its header and output, and its rows are `merchant_location = gateway_pc_attack_sim`.
  - **Changed from my proposal:** `experiments/e1_onchain.py` does **not** ask the merchant service to
    sign. A "sign this" endpoint would bypass the meter check that F3 exists for. E1 measures contract
    gas, which does not depend on whose keys sign, so it now uses a throwaway merchant key generated in
    memory, like its throwaway device (`merchant_location = throwaway_key_in_script`).
  - `scripts/e2e_m1.py` (M1, one machine, local anvil) is marked legacy and runs its gateway with
    `GATEWAY_MERCHANT_MODE=device_supplied`.
  - The CSVs gained `merchant_location` and `merchant_ms` (gateway → merchant round trip, for E2's
    `t_merchant_rtt`).
- **No `--legacy-merchant` flag**, as decided at F0: v2 behaviour is reproduced from the
  `results-v2` tag.

### F3 follow-up (author's review, 2026-12-01)

- **Timing allowance 0.25 s: approved as the default**, configurable per profile
  (`merchant_timing_allowance_s`). **E2 requirement:** record the false `meter_mismatch` rate (honest
  vouchers the merchant refused) under BOTH WiFi configurations, the default (power saving on) and the
  controlled one (power saving off). The study's data shows 187–518 ms network spikes with power saving
  on, above the 0.25 s allowance, so the default configuration is where false refusals would appear.
  Every E2 row already carries `merchant_location`, `merchant_ms` and the gateway's reason code;
  analysis counts `gatewayReason` starting with `meter_mismatch` per condition.
- **E1 with a throwaway merchant key: approved** (see J above).
- **Collusion residual: bounded once per CHANNEL, not per voucher; this was a bug, now fixed.** Within
  one session the bound held already: the comparison is cumulative and each reading time is checked
  against the merchant clock (±2 s), so a delayed request only moves where the merchant's window ends.
  But each new session got a fresh window ("now − one tick") and a fresh allowance. Colluders opening a
  new session per voucher, 0.2 s apart, accumulated **4.32 kWh of over-claim against a 40 Wh bound**
  over 150 vouchers (`docs/ai_errors.md` #15). Fixed in `merchant/service.py` / `merchant/meter.py`:
  1. the merchant compares **channel totals**: finished sessions' last countersigned readings
     (device and merchant) plus the current session's, so the allowance and skew window count once;
  2. a new session's window starts **no earlier than the merchant's own clock time of its last
     countersign on that channel** (sessions on one charger do not overlap);
  3. a session id that reappears after another session is refused (`session_reused`).

  Bound, for any colluding strategy that knows the merchant's model exactly:
  over-claim ≤ (`MERCHANT_CLOCK_SKEW_S` + `merchant_timing_allowance_s`) × max rate
  + (`meter_tolerance` + `meter_noise`) × true energy, i.e. ≤ 2.25 s × 14,656 mWh/s ≈ 33 Wh once per
  channel plus ≈ 1.6% of the energy. Tests (both assert that every greedy claim was accepted, so the
  bound is not met by simply refusing):
  `test_collusion_over_claim_is_bounded_per_session_not_per_voucher` (one session, 150 vouchers, 2 s
  apart, every request delayed 1.9 s) and `test_collusion_with_a_new_session_per_voucher_is_bounded_too`
  (150 sessions, 0.2 s apart). The second fails against the pre-fix merchant (`c25`) with exactly
  the 4.32 kWh above. Honest back-to-back sessions with real gaps still work
  (`test_honest_new_sessions_after_real_gaps_are_countersigned`).
- **Honest-merchant assumption (record for the paper).** The merchant's meter check protects
  **the merchant against under-claims** in every case: the merchant refuses to sign less than its own
  meter shows. It protects **the funder against over-claims only if the merchant is honest**. The
  merchant is the payee (through `payout`), so a dishonest merchant gains from over-claims and would
  simply countersign them. Against a dishonest merchant the funder's protections are elsewhere: the
  device must sign every voucher (3-of-3), the gateway's F2 rate limit applies when the gateway is not
  colluding, and the deposit caps the total loss.
- **First-request latency matters (smoke test v3-S2).** The merchant anchors a session's window at its
  first request, so any one-off delay on that request alone looks like a device over-report. The
  gateway's first-sight `paid` RPC was one (fixed: `GET /channel` primes it). Two more remain and are
  handled in F4 and E2: the TLS handshake (F4 must open the gateway→merchant connection before a
  session's first voucher and keep it alive) and WiFi waking from power save (E2 measures the false
  `meter_mismatch` rate under both WiFi settings).
- **Merchant allowlist entries must be valid IPs/CIDRs**; the service refuses to start otherwise
  (author's request after a placeholder slipped into `MERCHANT_ALLOWED_IPS`).

## F4 — TLS on all links

- **Own CA** (`scripts/make_certs.sh`): ECDSA P-256, SHA-256, IP SANs (the lab has no DNS), 825 days.
  It issues server certificates for the gateway and the merchant and client certificates for the
  gateway (mTLS to the merchant) and the device (optional mTLS). Keys are mode 600, `certs/` is
  gitignored, `ca.key` stays on the gateway PC, and the script refuses to overwrite an existing CA.
- **TLS 1.3 only.** uvicorn has no option for a minimum version, so `shared/tls.py` loads uvicorn's
  config and sets `minimum_version = TLSv1_3` on the SSL context it built
  (`test_tls12_clients_are_refused` fails without that line). Clients also refuse anything below 1.3.
- **Pinned CA, no system store.** `client_session` trusts only the project CA (`verify` = that file,
  `trust_env=False`, so `REQUESTS_CA_BUNDLE` cannot widen it). Tests: a client pinned to another CA
  fails, a server with a certificate from another CA is refused, and the environment's CA bundle is
  ignored.
- **mTLS gateway → merchant by default** (`MERCHANT_MTLS=1`). This completes F3-I ("IP allowlist now;
  mTLS in F4"); the allowlist stays as a second layer. Device → gateway mTLS is optional
  (`gateway_serve.py --mtls` / `GATEWAY_MTLS=1`, with `DEVICE_TLS_CERT`/`KEY` on the Pi).
- **No fallback to HTTP.** An `http://` URL is refused unless an explicit legacy flag is set:
  `ALLOW_PLAINTEXT_HTTP=1` (device), `GATEWAY_MERCHANT_PLAIN_HTTP=1` (gateway → merchant),
  `GATEWAY_PLAIN_HTTP=1` and `MERCHANT_PLAIN_HTTP=1` (servers). A failed handshake raises and is
  logged; the payment does not happen. Plain HTTP sent to a TLS port gets no answer.
- **Keep-alive, and the handshake is never on a voucher's path** (F3 finding: a one-off delay on a
  session's first merchant request looks like an over-report). The device opens its connection with
  `GET /health` / `GET /channel` before its first voucher. The gateway opens its merchant connection
  at startup (FastAPI lifespan, reported in `/health` as `merchantLink`). `timeout_keep_alive` is
  75 s on both servers (uvicorn's default of 5 s would drop the connection between 2–4 s gaps under
  load jitter). Test: five requests use one connection.
- **`tls_handshake_ms` is measured on a separate probe connection** (`measure_handshake`: TCP connect
  and TLS handshake timed separately), once per batch. It is what one handshake costs on that link,
  without putting it on the data path. CSV columns: `tls` (off/tls/mtls, device link),
  `tls_handshake_ms` (first run of a batch only), `merchant_tls` (gateway → merchant link).
- **Every caller moved:** device scripts use `transport_from_env`; `m2_setup.py` and
  `concurrency.py setup` get consent over the gateway's mTLS client; `runner.py` and `concurrency.py`
  preflight probe over https pinned to the CA (`shared.tls.get_json`); their default `--gateway` is now
  `https://`.
- **Local end-to-end** (anvil, real `make_certs.sh` certificates, `merchant.serve` + TLS gateway +
  device): TLS 1.3 on both links with handshakes ≈ 2.0 ms (device → gateway) and ≈ 2.1 ms (gateway →
  merchant) on localhost. 15 held vouchers on one connection: device round trip 15–32 ms,
  gateway → merchant 6.9–8.0 ms. An over-report of +10 Wh got `meter_mismatch`, close mined with
  payout = last held amount, a device with a wrong trust anchor was refused
  (`SSLCertVerificationError`), and plain HTTP to the merchant's TLS port was refused. These are
  localhost figures; E2 measures the LAN.

## F5 — signed gateway response

- **Struct:** EIP-712 `SettlementReceipt(address channel,uint256 nonce,uint256 cumulativeAmount,
  bytes32 txHash,uint256 chainId)`, signed with the gateway key under the same domain as vouchers
  (`shared/voucher.py`). It has its own typehash, so a receipt signature can never pass as a voucher
  signature. `chainId` is in the struct as the spec asks, and is also bound by the domain.
- **What the gateway signs:** only what it actually asserts. A voucher accepted on the hold path gets
  a receipt with `txHash` = 0 ("held, no transaction"); a settlement that mined successfully gets one
  with its `txHash`. A revert, a pipelined failure or calldata-only mode gets **no** receipt, so the
  device records the tick as unconfirmed instead of trusting a signed statement about a failed
  transaction. Signing time is reported as `receiptSignMs` (E5).
- **Whose address the device checks (decision; the spec says "the channel's gateway address").** The
  device has no RPC, and the gateway's own `GET /channel` is exactly what a third party on the network
  would forge. So the device **pins `GATEWAY_ADDRESS` in its own `.env`** at provisioning
  (`scripts/m2_setup.py` prints it) and refuses to start if `GET /channel` names a different gateway.
  The address is never taken from the response being verified.
- **Device check** (`device/receipt.py`): the signer equals the pinned address; channel, nonce and
  cumulativeAmount equal the voucher actually sent; chainId equals its own; txHash equals the txHash
  the response reports. Anything else is `invalid`, and no receipt is `missing`; both are logged. In
  `run_batch` / `run_load` an otherwise OK run with a non-verified receipt gets
  `status = unconfirmed`, so `analyze.py` (which filters `status == ok`) never counts it.
  Verification runs after t4, so it is not part of `latency_ms`; its cost is the CSV column
  `t_receipt_verify_ms` (E2 component). Columns added: `receipt`, `t_receipt_verify_ms`, and
  `reject_code` (the gateway's refusal code, for E2's false-`meter_mismatch` rate and E4).
- **Tests** (`gateway/test_receipt.py`, 10):
  - spec: a forged response signed by another key is detected; a response for a different nonce
    (a genuine gateway receipt for another voucher, replayed) is detected;
  - also: a tampered receipt, a txHash in the response that differs from the receipt, another chain
    or amount, no receipt for reverted or calldata-only results, pinning, and OK becoming
    `unconfirmed`.

  Removing the signer check fails the forged-key test; removing the nonce comparison fails the
  different-nonce test.
- **Limitation, as the spec notes for the report:** this protects against a third party, not against
  a lying gateway, which holds the key. The independent check is `scripts/verify_onchain.py`
  (implemented). It asks the chain through a **different RPC node** than the gateway's (it refuses
  the gateway's own `rpcHost`) whether each settled row's tx mined with status 1 to the contract,
  whether its `Settled` event carries the claimed channel, nonce and amount, and whether the
  channel's `paid` reached it. On the smoke-test v3-S1 CSV via Alchemy: 10/10 confirmed. A claim 1 wei
  too high was reported as a mismatch on both the event and `paid`.

## Experiment day design (author, 2026-12-01) — supersedes the block order in docs/experiment-day.md

- **E2 interleaved:** rounds of V0, V1, V2, V3 in seeded random order until n = 30 each (batch 5 =
  one session; round and order are CSV columns), all under **controlled WiFi**. Plus **V0 and V3
  interleaved under default WiFi** (power saving on; batch 3, so more sessions and more first
  vouchers) for the first-voucher false-`meter_mismatch` rate. No Ethernet sessions, no separate
  V0-repeat, never anything in parallel.
- **No manual switching:** all four gateways run side by side (`experiments/e2_stack.py`; V0 :8010 v2
  code from a results-v2 worktree, V1 :8011, V2 :8012, V3 :8013). The merchant serves mTLS on :8100
  and, for V1 only, plain HTTP on :8101 (`MERCHANT_PLAIN_PORT`), from one process and one state.
  Variants are chosen by flags (`GATEWAY_RECEIPTS`, `VERIFY_RECEIPTS`, plain-HTTP flags) and the Pi's
  per-variant overlays.
- **V0 merchant key:** a freshly generated throwaway "legacy merchant" key, made on the Pi and stored
  only in the Pi's V0 config (`~/iotpay-v2/.env`, 600). It is used only on the existing v2 contract
  `0xb746…4bF9` (runtime bytecode verified identical to `results-v2`) with a new v2 channel, and is
  deleted after the day. It does not affect results: ECDSA cost and gas are independent of the key.
- **Order rule (found in the dry run):** never send held vouchers on a channel before its settle-path
  batches. The gateway and merchant remember held nonces, the chain does not, and `run_batch` resumes
  from the chain. So E4 live (hold path) runs last on the V3 channel, after E2 and V3cc.
- **Sessions on one channel must be at least one tick apart** (dry-run finding). The device meter
  credits a session's first tick with a nominal tick of energy, while the merchant (#15) starts a new
  session's window no earlier than its last countersign on that channel. A device restarting a session
  sooner than one tick after its previous voucher would be refused. E2 batches on the same channel are
  tens of seconds apart, so E2 is unaffected; the live sweep waits a tick between trials. To state as a
  limitation.

## Merchant state is in memory only — known limitation (author, 2026-12-01)
- **Finding.** `merchant/service.py` keeps all per-channel state in a Python dict (`Merchant._chans`):
  channel totals of finished sessions (`closed_dev`/`closed_mer`), the current session and its window
  anchor (`last_seen`, `not_before`), the countersigned nonce, baseline and signature, and the set of
  finished session ids. Nothing is written to disk. A merchant restart (service restart, crash, Pi
  reboot) therefore forgets every channel.
- **Seen on 2026-12-01:** the Pi rebooted at 20:50:57 UTC (cause unknown) and the merchant restarted
  with it. Every v3 channel it had served became "new" to it again. That is also what makes the
  delay-injection trials possible without opening new channels, which shows the effect plainly.
- **Consequences:**
  1. **The cross-session collusion bound (#15) resets.** The bound holds per channel only while the
     merchant remembers the channel. After a restart, accepted over-claims start a fresh allowance.
     A colluding device + gateway that can trigger restarts regains ≈ 3.66 Wh + 1.1 % per restart.
  2. **The allowance resets** to its small fresh-channel value. On an aged channel that makes the
     merchant *stricter* (a channel-total allowance of tens of Wh drops to ≈ 3.66 Wh + 1.1 % of the
     new session), so honest timing noise is more likely to be refused right after a restart.
  3. **Session windows and `session_reused` protection reset.** A pre-restart session id could be
     reused, and the "not before the last countersign" window rule has no history.
  4. **Nonce / resubmission memory resets.** A held voucher resent with `close` after a restart
     gets a new reading instead of the stored signature. This is harmless for funds (the contract
     enforces nonce and monotonicity), but it can now be refused.
- **Fix (not implemented):** persist `_Chan` per channel in SQLite under `/etc/iotpay-merchant` or
  `/var/lib/iotpay-merchant` (owner `merchant`, 600), written in the same transaction as each
  countersign (write-ahead), and loaded at startup. The meter's per-session state (gain, session
  start) must be persisted with it, or a restart mid-session must end the session explicitly.
  Alternative: rebuild channel totals from the chain (`paid`) on startup. That is insufficient,
  because held vouchers never reach the chain.
- **Paper:** a limitation of the prototype (`docs/report_v3.md`, section 9), not of the design.

## v3.1 G1 — profile `toll` (author's answers, 2026-12-02)

- **Same contract, same Voucher.** No change under `contracts/` (`git diff results-v3 -- contracts` is
  empty); a toll session settles and closes on the v3 PaymentChannel (`e2e/test_toll_anvil.py`).
- **New simulator kinds, rate limit set directly (author's answer 1).** `config/service_profiles.json`
  gains `simulator.kind`: `kwh_meter` (ev, unchanged) and `segment_counter` (toll); `sensor_sampler` and
  `request_counter` follow in G2/G3. A kind other than `kwh_meter` must set `max_units_per_second` (the
  gateway's limit) and `merchant_allowance_units` directly; ev_charging still derives both, so its values
  and behaviour are unchanged (all 278 pre-existing tests pass untouched). The profile loader refuses a
  direct limit below the honest maximum (rate × (1 + jitter) × (1 + meter_noise)), since every honest
  session would then be `implausible_rate`.
  - `segment_counter` reuses the shared rate model (`shared/charger.py`): the "power" is the speed in km/h
    and a unit is a segment (units per display unit = segments per km). Device and operator integrate the
    same seeded road model on their own clocks with their own gain, exactly like the charger.
  - **Tick = segment boundary crossed (author's G1 review).** The device is a simulated odometer
    (`device/sensor.SegmentCounter`): it integrates the road model on its own clock from the session start,
    applies its own gain, and reports floor(distance / 100 m) as the cumulative count; a tick fires when that
    count goes up (`tick()` waits for the next boundary). My first version ticked every 4 s and billed
    ≥ 1 segment per tick (the kWh meter's F2-D floor), which over-billed ≈ 2 % whenever the vehicle drove
    below 90 km/h, a systematic overpayment (`docs/ai_errors.md` #35). Now the count is exactly
    floor(odometer): with counter error off it equals floor(true distance) at every tick, and with the
    operator also error-free the gap is ≤ 1 segment and does not grow over 30-minute trips at 70, 90 and
    125 km/h (`device/test_meter_toll.py`). `tick_seconds` (100 m at 90 km/h = 4 s) is only the nominal
    interval: pacing, display, and the operator's "one nominal segment before the first request" anchor.
  - Toll values: 100 m segments, nominal 90 km/h ±5 %, limit 130 km/h = 0.3611 segments/s, bucket 30 s
    (10.8 segments), `meter_noise` 0.02 (±1 segment per 50) on BOTH counters.
  - **Tolerance, same rule as ev_charging (author's point 2).** Each counter's gain error is fixed per session
    and drawn from ±`meter_noise`, on the device (`SegmentCounter`, `meter_noise` from the profile) and on the
    operator (`merchant/meter.py`). The two can sit at opposite ends, so
    `meter_tolerance = 2 × meter_noise × 1.1` (10 % margin): ev_charging 2 × 0.5 % × 1.1 = 1.1 %, toll
    2 × 2 % × 1.1 = 4.4 %. The operator countersigns iff
    |device total − operator total| ≤ meter_tolerance × operator total + `merchant_allowance_units`.
    With the odometer tick the honest gap is smaller than with the fixed tick; **4.4 % is kept anyway**, it is
    derived from the stated counter error, not tuned to the measured gap.
  - **Price:** 4e12 wei per segment (configurable). Illustrative only, at the study's rate
    (2,228.86 EUR/ETH, as in `experiments/analysis/v3_table27.csv`): 4e12 wei = €0.0089 per 100 m
    (€0.089/km). For G4 a `toll_scaled` profile may lower it; it must carry "scaled" in its id and in every
    CSV row.
- **serviceRef deviates from the spec formula (author's answer 2).** Spec: `keccak256(sessionId ‖
  segmentId ‖ timestamp)`. Implemented: `segmentId` **is the cumulative segment count** of the session and
  must equal `cumulativeUnits` (scheme `session_segment_timestamp_v1`, byte layout of the v2 scheme). Reason:
  the gateway and the operator check the plaintext units against their limits and their own count; only if
  the hash covers the cumulative count are those plaintext units bound to what the device signed. A
  `segmentId` that differs from the count is `serviceRef_mismatch`. The byte layout equals ev's; which scheme
  a serviceRef uses follows from the profile, fixed per gateway, merchant and channel.
- **Merchant allowance in whole units, minimum 1 (design point accepted).** The ev allowance is 0.25 s of the
  max rate; for toll that is 0.09 segments. Early in a trip an honest OBU and the operator differ by one
  segment (both counters floor with their own gain, and the operator's window starts one nominal segment
  before its first request, not at the OBU's session start), so the ev rule would refuse honest
  vouchers (`test_honest_counts_differ_by_one_segment_early_which_is_why_the_allowance_is_whole_units`).
  `merchant_allowance_units` (integer ≥ 1, checked at load) replaces it for counter kinds. The operator's
  reading is floored (`COUNTER_KINDS`): a counter reports whole segments.
- **Burst (design point accepted).** The token bucket is unchanged, so speeding is refused only once the
  bucket is spent, not on the first voucher. Unit-level times at 160 km/h: ≈ 13.5 s from a fresh channel
  (bucket starts at slack_s = 5 s of 130 km/h = 1.8 segments), ≈ 121.5 s after the channel idled (full
  30 s bucket); at 135 km/h ≈ 707 s (`gateway/test_policy_toll.py`, simulated clocks). A smaller bucket
  appears only in `test_unit_test_only_bucket_refuses_speeding_sooner`, labelled as such; the live profile
  keeps 30 s. Live P3 over-rate trials (author): 160 km/h only, a fresh-channel case and a full-bucket case,
  each run until `implausible_rate`, reporting the time to rejection; no 135 km/h live run.
- **Run scripts:** `--power-kw` / `--tick-seconds` now default to the profile's values (`None`), so a toll
  run needs no kW flags; an explicit value that disagrees with the profile is still refused. For ev the
  defaults equal the old ones (50 kW, 2 s).
- **Local end-to-end rig** (`e2e/anvil_rig.py`, reused by G2/G3): anvil, the v3 artifact, fresh random keys
  funded with `anvil_setBalance` (never anvil's dev keys), the real gateway app with `submit` on, the real
  merchant app and the real device agent, in real time; HTTP in-process (TLS is covered by `shared/test_tls.py`).

## v3.1 G2 — profile `sensor_data`, seller-first (author's approval, 2026-12-02)

- **Same contract, same Voucher** (rule 10): all three parties sign the same EIP-712 voucher digest; who
  signs first is off-chain only. Settle and close on the v3 PaymentChannel: `e2e/test_sensor_anvil.py`.
- **Message flow (approved): pull through the gateway, two round trips, no new network path.**
  1. buyer (device role, Pi) → gateway `POST /offer {channel, sessionId, nonce, baseline, profile}` (TLS);
  2. gateway → sensor `POST /offer` over the existing mTLS link, adding `lastAccepted` from its relay record;
  3. the sensor (merchant role, merchant service on the Pi, own key) waits for its next sample, builds the
     voucher, signs the voucher (`sigMerchant`) and the reading (`sigReading`), and returns the offer;
  4. the gateway records the relayed offer and returns it to the buyer;
  5. the buyer verifies (below) and countersigns, then `POST /voucher` with `sigDevice` + the sensor's
     `sigMerchant` + the plaintext fields;
  6. the gateway checks the device signature, the F2 policy (serviceRef, amount, rate), that the voucher
     is the offer it relayed (`offer_not_relayed`), and that `sigMerchant` recovers to the channel's merchant;
     then it countersigns and settles or holds.
  - **Limitation (study): lab detour.** Buyer and sensor run on the same Pi (separate Linux users), so
    every reading goes Pi → PC → Pi → PC → Pi before the payment voucher; a real deployment would put them
    on different hosts.
- **`merchant_sig_from_device` lifted only for `first_signer = seller`** (approved). For buyer-first
  profiles the gateway still refuses a device-supplied merchant signature (F3). For seller-first it accepts
  the sensor's signature carried by the buyer only if it recovers to the channel's merchant AND the voucher
  (nonce, cumulativeAmount, serviceRef, deadline) is the offer this gateway relayed, or the last accepted one
  again (resent with `close`).
- **Fair exchange (author's required change).** The buyer sees the reading before it signs; a seller-first
  flow cannot avoid that. Bound: the sensor keeps **at most one unpaid offer per channel**.
  - The gateway keeps a relay record per channel: the offer it relayed last and the last offer it saw
    accepted (held, or settled with a successful transaction). Each `/offer` call to the sensor carries
    `lastAccepted = {nonce, cumulativeAmount}` from that record.
  - The sensor issues offer n+1 only if `lastAccepted` equals its own last offer n; otherwise it refuses with
    **`unpaid_offer`** and issues nothing (a new session does not escape it). Asking again for offer n returns
    the same offer (`repeat: true`), no new reading. An acceptance the sensor never offered is refused
    (`unpaid_offer`, or `bad_acceptance` if no offer is pending).
  - Tests: `gateway/test_sensor_flow.py::test_a_buyer_that_takes_a_reading_and_never_signs_gets_no_more`
    and `merchant/test_sensor_offer.py::test_a_buyer_that_never_pays_costs_exactly_one_reading`: the sensor's
    loss is exactly one reading per channel; paying offer n late reopens the channel.
  - **Residual risk (study limitations):** (1) one reading per channel is always at risk; (2) a gateway
    colluding with the buyer can report an acceptance that never happened, so the bound then relies on the
    gateway; (3) the relay record and the sensor's state are in memory only (see the restart rule below).
  - **Restarts fail closed (author's decision).** Gateway and sensor state is memory-only. A gateway restart
    must NOT unblock a channel: the restarted gateway has no relay record, cannot report the pending offer as
    accepted, and the sensor refuses with `unpaid_offer`, so **a gateway restart with a pending offer requires a
    new channel** (`gateway/test_sensor_flow.py::test_gateway_restart_with_a_pending_offer_fails_closed`).
    Otherwise a gateway colluding with the buyer could restart to get free readings. In this implementation the
    sensor keeps its last offer pending until the next `/offer` reports it, so in practice any gateway restart
    ends the channel. **A sensor restart puts at most one more reading at risk** (it forgets its pending offer).
    Study limitation.
- **Buyer checks before countersigning** (`device/buyer.py`; any failure: no signature, nothing sent, state
  not advanced): `sigReading` and `sigMerchant` recover to the sensor address pinned in the buyer's env
  (`SENSOR_ADDRESS`, never from the response) → `bad_sensor_signature`; `readingHash = keccak256(reading text)`
  → `reading_hash_mismatch`; towerId = the profile's → `wrong_tower`; channel → `wrong_channel`; serviceRef
  recomputes → `serviceRef_mismatch`; `cumulativeReadings` = readings received in the session + 1 →
  **`count_mismatch`** (approved; the buyer-side counterpart of `meter_mismatch`); nonce → `stale_nonce`;
  amount = session baseline + price × count → `amount_mismatch`; deadline in (now, now + 600 s] → `bad_deadline`.
- **Exact encodings (author's answer 4).**
  - `towerId`: a UTF-8 string; wherever hashed or signed it is `keccak256(utf8(towerId))`, 32 bytes
    (`shared/profiles.tower_id_hash`).
  - `readingHash = keccak256(utf8(reading))`, where `reading` is the sensor's canonical JSON text (sorted keys,
    no spaces), transmitted as that exact text.
  - serviceRef (scheme `reading_tower_count_timestamp_v1`) = `keccak256(readingHash:bytes32 ‖
    keccak256(utf8 towerId):bytes32 ‖ cumulativeReadings:uint256 big-endian ‖ timestamp:uint64 big-endian)`;
    `cumulativeReadings` must equal `cumulativeUnits`; `sessionId` is plaintext only.
  - `SensorReading(address channel, bytes32 towerId, string sessionId, uint256 cumulativeReadings,
    bytes32 readingHash, uint64 timestamp)`, EIP-712 under the voucher domain (`MagisVoucher`/`1`, chainId,
    contract), own typehash, so it can never pass as a voucher or receipt signature. `channel` binds a reading
    to the buyer's channel.
- **Sampling and rate.** `simulator.kind = sensor_sampler`, one sample per `sample_interval_s` = 2 s; the
  sensor sells a channel its next sample only a full interval after the last one it sold there (not just at
  the next 2 s grid boundary; `docs/ai_errors.md` #37). The gateway limit is set directly:
  `max_units_per_second` = 0.5 readings/s, same token bucket (30 s cap = 15 readings; a fresh channel starts
  at slack 3 s = 1.5 readings), so readings faster than the sampling rate are refused only once the bucket is
  spent (1 reading/s on a fresh channel: within seconds; `gateway/test_sensor_flow.py`). No merchant-meter
  comparison: the sensor is the source and the buyer counts, so `merchant_allowance_units` is not required
  for seller-first profiles.
- **Price:** 1e12 wei per reading (configurable). Illustrative only, at the study's rate 2,228.86 EUR/ETH:
  €0.0022 per reading.
- **Timing for P1 (author).** t0 = the buyer's offer request; the buyer also has the voucher POST instant
  (`HttpTransport.last_marks.t_send_ns`), `offer_ms` (offer round trip) and `t_reading_verify_ms` (checks
  only, signing excluded; `device/buyer.Purchase`). The P1 CSV must report latency both from the offer request
  (t4 − t0) and from the voucher POST (t4 − t_send), so sensor_data is comparable with ev_charging on the same
  path segment (written by the G4 runner).
- **Endpoints:** gateway `POST /offer` (seller-first gateways only; `not_seller_first` otherwise). Merchant
  service `POST /offer` for a seller-first profile; its `/countersign` refuses with `seller_first`.

## v3.1 G3 — profile `agent_compute` (author's up-front decisions, 2026-12-02)

- **Same contract, same Voucher.** An AI agent's requests settle and close on the v3 PaymentChannel
  (`e2e/test_agent_anvil.py`); `contracts/` is unchanged since `results-v3`.
- **Roles.** The agent script runs in the **device role on the Pi**, like the other profiles, so P1 is
  comparable (author's point 4). The simulated **edge server** is the merchant role (merchant service on the
  Pi, its own key) and counts served requests. Unit = one served request; price 1e12 wei per request
  (configurable; illustrative only, at the study's rate 2,228.86 EUR/ETH: €0.0022 per request).
- **Simulator kind `request_counter`.** The agent makes requests at `requests_per_s` = 0.5 (one per 2 s,
  the ev tick). It is the same boundary counter as toll (`device/sensor.SegmentCounter`): a tick is one more
  request served, count = floor(rate × time since session start), exact. The edge server counts with the
  same model on its own clock, floored (`COUNTER_KINDS`). The loader refuses a `request_counter` with any
  `jitter` or `meter_noise`. serviceRef scheme `session_requests_timestamp_v1` =
  keccak256(keccak256(sessionId) ‖ cumulativeRequests:uint256 ‖ timestamp:uint64), with
  `cumulativeRequests` = `cumulativeUnits` (bound to the signed voucher, as toll's segmentId).
- **Tolerance (author's point 2): no physical noise.** By the G1 rule `meter_tolerance = 2 × meter_noise ×
  1.1 = 2 × 0 × 1.1 = 0`, and `merchant_allowance_units = 1` (one request in flight). So the edge server
  countersigns iff |agent count − server count| ≤ 1, at any point of a session; unlike ev_charging the
  allowance does not grow with the total (`merchant/test_merchant_agent.py`: +2 refused after 5, 100 and 500
  requests). Not tuned to data. Honest counts differ by at most 1 while the request latency varies by less
  than one request interval (2 s); a larger latency change between a session's first request and a later one
  would be a false `meter_mismatch`, the same mechanism as ev's first-request delay (report_v3 §9).
- **Rate (spec):** `max_units_per_second` = 1.0 request/s, the edge server's limit, set directly; same token
  bucket (fresh channel starts with slack 3 s = 3 requests, cap 30 s = 30 requests). 2 requests/s is refused
  as `implausible_rate` once the starting slack is spent (a few seconds; `gateway/test_policy_agent.py`).
- **Budget (author's point 1): `max_amount_per_window` is a SLIDING window** over accepted amounts
  (Δ cumulativeAmount per accepted voucher, gateway clock): `gateway/policy.py` keeps (t2, Δ) per channel and
  drops entries older than `window_s`, so the budget cannot be doubled at a window boundary. Live profile:
  40 requests (4e13 wei) per 60 s; the nominal agent uses 30.
  - Boundary test `test_sliding_window_cannot_be_doubled_at_a_window_boundary`: one request at t = 0 and 39
    in [31.5, 58.5] s; in [60, 90) s only 1 more is accepted (the t = 0 entry expired), where a fixed window
    restarting at 60 s would allow 40; every 60 s span holds ≤ 40.
  - **Order of checks:** the budget is part of the F2 policy, which runs after the device signature and
    BEFORE the gateway asks the edge server; a refusal is `budget_exceeded`, HTTP 422, no merchant request,
    nothing sent (`gateway/test_agent_flow.py::test_over_budget_is_refused_before_the_edge_server_is_asked`,
    with a smaller budget labelled UNIT-TEST-ONLY BUDGET). Only accepted vouchers enter the window.
- **Deposit = absolute budget cap (author's point 3)**, enforced by the existing contract check
  `cumulativeAmount <= deposit` (`"exceeds deposit"`). `test_deposit_is_the_absolute_cap_enforced_by_the_contract`:
  deposit = 3 requests; requests 1–3 settle; the 4th passes budget, rate and the edge server, but the
  gateway's gas estimate reverts (`exceeds deposit`), so it answers 422 and sends nothing; `paid` stays at
  the deposit. No contract change.
  - **Gap found and fixed (author, after G3; `docs/ai_errors.md` #40):** the gateway did not read the deposit,
    so on the HOLD path it accepted (and had the merchant countersign) vouchers above it; only the final
    `close()` reverted. Present since v3 for ev_charging. See "Deposit check in the gateway" below.
- **Known pre-existing behaviour (author: leave it): nonce after a failed gas estimation.** The F2 policy
  commits a voucher after the merchant countersigns and before the transaction is submitted, so a settle that
  the gateway's gas estimate rejects (any revert reason) is still the policy's latest voucher and the next voucher
  must carry a higher nonce. No effect on funds: nothing is sent or paid, and the contract enforces nonce and
  monotonicity on its own. Present since v3 F2/F3; unchanged.

## Deposit check in the gateway (v3.1, all profiles; author's request after G3)

- **Rule:** the F2 policy refuses a voucher whose `cumulativeAmount` exceeds the channel's deposit with
  **`exceeds_deposit`** (HTTP 422, nothing sent), on the settle AND the hold path, before the merchant / edge
  server is asked (`gateway/policy.py`, step 0 of `admit`). The contract's own check
  (`cumulativeAmount <= deposit`, "exceeds deposit") is unchanged and still independent.
- **Where the deposit comes from:** it is immutable after `open()`, so it is read once per channel, by the
  same `channel_state` read that already gives `paid` (GET /channel, which every device calls first, or the
  policy's first-sight `paid` RPC) and kept for the process lifetime (`ServicePolicy.note_deposit`). No
  voucher waits on an RPC of its own for it (the first-request delay lesson, #16). It is unknown only when a
  test replaces the policy's `paid` source (unit tests without a chain), in which case the check does not run;
  in the gateway every first-sight path goes through `channel_state`.
- **Seller-first:** `/offer` checks the sensor's offer against the deposit before relaying it; an offer above
  it is refused (`exceeds_deposit`) and the buyer never receives the reading (the sensor's offer stays pending;
  the channel is exhausted anyway).
- **Honest behaviour unchanged:** all pre-existing tests pass untouched. Tests: `gateway/test_deposit_cap.py`
  (ev_charging and agent_compute held vouchers above the deposit refused with the merchant / edge server never
  called; an honest ev session within the deposit unaffected; a sensor offer above the deposit not relayed) and
  `e2e/test_agent_anvil.py::test_deposit_is_the_absolute_cap_gateway_and_contract` (on anvil: the gateway
  refuses on both paths, and the same voucher signed by all three still reverts at the contract).

## v3.1 G4 — experiment day decisions (author, 2026-12-02)

- **D1, scaled prices:** `sensor_data_scaled` and `agent_compute_scaled` = the approved profiles at price / 100
  (1e10 wei per reading / request; the agent budget scales with it: 4e11 wei per 60 s = 40 requests). "scaled"
  is in the id and in every CSV row, like `toll_scaled`.
- **D2, dishonest sensor:** `iotpay-merchant@sensorfault` on :8121, own throwaway key, `MERCHANT_SENSOR_FAULT=1`
  in its env file only. `POST /fault {channel, mode, pct, after}` (modes `fast`, `overcount`, `wrong_key`)
  exists only on that instance; the honest sensor has no route and its offers are unchanged
  (`merchant/test_sensor_fault.py`). Every offer of the fault instance says which fault produced it, and
  every P3 sensor row records the instance (address:port) and the fault. The service refuses the flag on a
  buyer-first profile; the setup script refuses it on any other instance.
- **D3:** ev_charging is not repeated in P3; the report cites the v3 E4 fresh-channel results.
- **D4:** P3 deposits stay locked (hold path, no close); afterwards `experiments/p3_violations.py verify`
  reads every P3 channel on chain (paid = 0, nonce = 0, open, deposit as opened) and lists the addresses.
- **P4 validation rule:** the v2 baseline is re-simulated with the new Ethereum node at the same two blocks
  first. A label passes if it equals the 2026-10-14 value, or (not for deploy) differs by a multiple of 12 gas
  (6 for labels that average two calls), |Δ| ≤ 48: the calldata zero-byte noise of freshly generated
  signatures (16 vs 4 gas per byte). Implemented in `experiments/p4_costs.py` (a separate script, not
  `costs.py --at-block`, so `costs.py` and its v2 outputs stay untouched).
- **"Attestor agrees" P3 variants (author, after the dry run):** the gateway's rate limit and budget exist
  for the case where the attestor agrees with an over-claim (collusion, or a real service above the plausible
  rate), so P3 must show that layer on its own. Two attestors with a **rate switch**
  (`MERCHANT_RATE_SWITCH=1`, `POST /rate {channel, factor}`: the service on that channel really runs at
  factor x nominal, and the new-session window is one tick of the actual service, tick / factor) run on the
  gateway PC (`experiments/rate_attestors.py`): toll operator :8111, edge server :8131, plain HTTP on
  127.0.0.1, throwaway keys deleted after P3, `merchant_location = pc_rate_attestor` in every row. Never on
  the Pi (the setup script fails if a Pi env file has the flag). The gateway-layer timing is in seconds; the
  missing mTLS hop to the Pi (tens of ms) does not change it. The Pi merchants run the same code
  (setup script re-run by the author after the #46 fix, before live P1, 2026-12-02); with no rate switch
  their factor is always 1, the honest behaviour.
- **Budget trial redesign:** 0.9 requests/s (inside the 1 request/s limit) against the agreeing edge server
  (it really serves 0.9 req/s), so only the 40-per-60 s budget can bind. The first design (0.9 req/s against
  the honest edge server at 0.5 req/s) could never reach `budget_exceeded`: the edge server refuses the
  over-count within seconds and refused requests never count towards the budget (ai_errors #45).
- **Why the full stack refuses toll sooner after an idle (31 s vs 121.5 s at unit level):** a voucher the
  attestor refuses is not committed in the gateway (two-phase, #12), so after the attestor's first refusal
  the gateway's channel state stays at the last countersigned voucher (about 6.75 s). Every later voucher is
  then priced as everything claimed since that voucher (growing at the full 0.444 seg/s), against the frozen
  tokens plus refill, capped at 10.83 segments: refusal about 10.83 / 0.444 = 24.4 s later. At unit level
  every voucher commits and only the excess over the limit (0.083 seg/s) drains the full bucket: 121.5 s. The
  real policy code reproduces both (`experiments/p3_bucket_replay.py`, `experiments/test_p3_bucket_replay.py`,
  `experiments/analysis/v3_1_p3_bucket_replay.json`: 121.5 s and 31.5 s; fresh channel 13.5 s in both
  modes). The effect only makes the gateway stricter after an attestor refusal; honest traffic is unaffected.

### P3 sizing against every layer (before running; #18/#34/#39/#45)

Layers in order: gateway deposit (`exceeds_deposit`), gateway bucket (`implausible_rate`), gateway budget
(`budget_exceeded`), attestor (`meter_mismatch`: |device − attestor| > tolerance × attestor total + allowance),
buyer (sensor). Parameters from `config/service_profiles.json`: toll limit 0.3611 seg/s, fresh bucket 1.81
seg, cap 10.83 seg, tolerance 4.4 % + 1 seg, nominal 0.25 seg/s; agent limit 1 req/s, fresh bucket 3, cap 30,
tolerance 0 + 1 request, nominal 0.5 req/s, budget 40 per 60 s; deposit 200 units per P3 channel.

| case | gateway bucket | budget | attestor | expected first |
|---|---|---|---|---|
| toll rate_fresh (honest operator) | 13.5 s | — | device − operator grows 0.19 seg/s vs allowance about 1 seg: ~6–9 s | attestor |
| toll rate_full (honest operator) | 31.5 s (frozen bucket, above) | — | as above, ~9 s after the idle | attestor |
| toll rate_fresh_agree | 13.5 s | — | agrees (gains ±2 % each < 4.4 %) | gateway |
| toll rate_full_agree | 121.5 s (cap 240 s) | — | agrees | gateway |
| toll over8 (+4.8 at 60) | tokens about cap 10.8 ≥ 5.8: passes | — | 4.8 > 1 + 2.6 = 3.6 | attestor |
| toll over30 (+3 at 10) | tokens about 6.2 ≥ 4: passes | — | 3 > 1.4 | attestor |
| agent rate (honest edge) | ~3 s | not reached | over by > 1 request at ~1.5 s | attestor |
| agent rate_agree | ~3 s | not reached | agrees (window tick / factor) | gateway |
| agent over8 (+2 at 25) | tokens 28 ≥ 3: passes | 27 ≤ 40 | 2 > 1 | attestor |
| agent over30 (+3 at 10) | tokens 13 ≥ 4: passes | 13 ≤ 40 | 3 > 1 | attestor |
| agent budget (0.9 req/s, agreeing edge) | 0.9 < 1: never | request 41 at about 45 s | agrees | gateway (budget) |
| sensor rate (fault `fast`) | 2nd reading 0.5 s after the 1st | — | (seller-first: none) | gateway |
| sensor over8 / over30 / badsig | not reached (buyer refuses before POST) | — | — | buyer (device) |

No trial can reach `exceeds_deposit` (largest claim about 55 units < 200).

Correction after the live run (ai_errors #47): the gateway's elapsed time is min(device Δt, gateway Δt) and
the device timestamp is whole seconds, so a toll fresh-channel trial can reach `implausible_rate` at voucher 4
(≈ 9.1 s) instead of voucher 6 (≈ 13.5 s); it did in 2 of 6 live trials, once on the same voucher the honest
operator refuses, where the gateway (policy before the merchant call) is the first refusing layer.

### Counter attestors on multi-session channels (found in the G4 dry run, ai_errors #46)

- **Channel total, floored once.** For counter profiles (toll, agent) the attestor sums its EXACT
  per-session readings and floors only the channel total. Flooring every session's reading lost up to one
  unit per session, so an honest 10-session channel (the P1 shape) was refused after two sessions.
- **Asymmetric bound.** Over-claims (device > attestor): `device − floor(Σ exact) ≤ tolerance × total +
  allowance`, exactly as before; more sessions give no extra room (session farming, #15, stays refused:
  `test_one_extra_unit_per_session_is_still_refused`). Under-claims (device < attestor): the same bound
  plus less than one unit per finished session, the partial unit in progress when a session ended, which a
  device billing whole units never charges. The merchant loses at most that partial unit per session, which
  is the nature of per-unit billing, not an attack surface: a device can only under-pay, by less than one
  unit, at a session end.
- ev_charging (kWh, not a counter) is unchanged: no floor, no slack, identical refusal text.
