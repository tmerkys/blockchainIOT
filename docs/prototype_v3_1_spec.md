# Prototype v3.1: service profiles and completing the experiment

For the coding assistant (Claude Code) in `tmerkys/blockchainIOT`. Author: Merkys Tunkevičius. Prepared 2026-12-02.
Continues `docs/prototype_v3_spec.md` (v3). Put this file in the repo as `docs/prototype_v3_1_spec.md`.

---

## A. PROMPT (paste first)

```
You are continuing the v3 work in the blockchainIOT repository. Read docs/prototype_v3_spec.md,
docs/report_v3.md, docs/decisions.md and docs/ai_errors.md first, then docs/prototype_v3_1_spec.md.
Execute v3.1 phase by phase (G0–G6) in order, on a new branch v3.1-profiles from v3-security.

Rules (same as v3, still binding):
1. Before changing anything, read the relevant code and confirm the spec's assumptions. If something
   does not match, STOP and tell me. Do not guess.
2. After each phase stop and summarise: files changed, tests added, all tests pass, what is unclear.
   Start the next phase only after I confirm. Exception: during the experiment day (G4) you may run
   the sessions one after another without asking, if every pre-flight check passes.
3. Do not modify or delete results-v1, results-v2 or results-v3 data or tags.
4. Never print, log or commit private keys or RPC access tokens. .env files and certs/ are never
   committed. ca.key never leaves the PC. Error messages must never echo env values.
5. Testnets only. Mainnets read-only (eth_simulateV1, eth_feeHistory).
6. No invented numbers. Every number in the report comes from a CSV/JSON in the repo; cite the file.
   Predictions in this spec are hypotheses, not results.
7. Log every AI mistake in docs/ai_errors.md, continuing the numbering (#34 onwards).
8. Keep the Co-Authored-By trailer in commits.
9. Code, comments, commits, docs in English; the final report docs/report_v3_1.md in Lithuanian.
10. The Voucher struct and the PaymentChannel contract must NOT change. If a profile seems to need a
    contract change, STOP and explain. The whole point of G1 is to show the same contract serves
    all profiles.
11. Before any live session: check the Base Sepolia balance, read the current L1 fee from the
    GasPriceOracle and print a cost estimate; abort if the estimate exceeds 50 % of the balance
    (see ai_errors #31).
```

---

## B. GOAL

v3 tested only the `ev_charging` profile. The thesis must show that the same architecture
(device → gateway → independent merchant/attestor → same 3-of-3 contract) serves other M2M
micropayment scenarios, and that it is the **contract and the attestor role**, not EV charging,
that make it work. v3.1 also closes the open measurement items from report_v3 §9 so the thesis does
not rely on Δ-method estimates.

---

## C. PHASES

### G0. Setup
- Branch `v3.1-profiles` from `v3-security` (at tag `results-v3`). `forge test` 75/75, pytest all pass.
- Confirm where profiles are loaded (`config/service_profiles.json`), how the device simulator is
  selected, how the merchant meter is selected, and what `budget_exceeded` currently does.
- **Acceptance:** written summary; assumptions confirmed or refuted.

### G1. Profile `toll` (road tolls)
- Unit: road segment of 100 m. Device role = vehicle on-board unit; attestor (merchant role) =
  toll operator with its own segment counter (independent noise, e.g. ±1 segment per 50).
- `max_units_per_second` from 130 km/h (≈ 0.361 segments/s) with the same token-bucket logic as
  `ev_charging` (30 s capacity, refill by min(device Δt, gateway Δt)).
- `serviceRef = keccak256(sessionId ‖ segmentId ‖ timestamp)` with `segmentId` = the cumulative segment
  count (= `cumulativeUnits`), so the plaintext units are bound to the device-signed voucher
  (updated 2026-12-02, docs/decisions.md G1); price per segment configurable.
- Tick = segment passed (simulated at a configurable speed, default 90 km/h ⇒ one tick per 4 s).
- Tests: plausible voucher passes; speed above limit → `implausible_rate`; serviceRef mismatch;
  operator counter mismatch beyond tolerance → `meter_mismatch`.

### G2. Profile `sensor_data` (a sensor sells readings)
- `first_signer = seller`. The sensor (merchant role, runs as the merchant service) produces a
  reading, builds the voucher, signs the voucher **and** the reading. The buyer (device role)
  checks the sensor's signature on the data, then countersigns the voucher. Gateway checks as
  usual and countersigns. Funds to `payout` (the sensor owner's cold wallet).
- `serviceRef = keccak256(readingHash ‖ towerId ‖ cumulativeReadings ‖ timestamp)`, `sessionId` sent in
  plaintext (updated 2026-12-02: binds the plaintext count to the signed voucher). Unit = one reading.
- `max_units_per_second` = sensor sampling rate (configurable, default 1 reading / 2 s).
- Decide and record in docs/decisions.md the message flow for seller-first signing with the
  existing gateway→merchant mTLS link. Do not add a new network path unless necessary; if needed,
  STOP and propose.
- Tests: buyer refuses a reading with a bad sensor signature (no countersign, nothing sent);
  readings faster than the sampling rate → `implausible_rate`; serviceRef mismatch.

### G3. Profile `agent_compute` (AI agent buys compute)
- Device role = script agent; attestor = simulated edge server that counts served requests.
- Unit = one request; price per request configurable.
- Gateway policy: `max_amount_per_window` (budget per N s) → `budget_exceeded`; deposit = absolute
  budget cap. Also `max_units_per_second` (server rate limit).
- Tests: within budget passes; over budget → `budget_exceeded` (HTTP 422, nothing sent); server
  count mismatch → `meter_mismatch`.

For every profile (G1–G3): one anvil end-to-end test. No contract change (rule 10).

### G4. Experiment day (Base Sepolia, controlled WiFi config, same RPC node for all sessions)

| ID | What | How | Output |
|---|---|---|---|
| **P1** | Profiles: settlement per tick | `ev_charging` (control, same day), `toll`, `sensor_data`, `agent_compute`; full v3 path; n = 30 per profile; profiles interleaved in random order in blocks of 3 | latency_ms and components per profile; settle gas per profile (from receipts); Welch tests vs `ev_charging` |
| **P2** | Profiles: channel mode | Each profile: 50 ticks on the hold path, then one `close()` | close gas, gas per tick, device time per tick, rejections |
| **P3** | Profiles: violations live | Per profile, fresh channel per trial, 3 repetitions: over-rate (toll speed, sensor rate, agent request rate), mismatch vs attestor (+8 %, +30 %), agent budget exceeded | which layer rejected (gateway / merchant / device), reason code; confirm `paid = 0` on chain afterwards |
| **P4** | Mainnet cost simulation for the v3 contract | `experiments/costs.py` with the v3 contract and the same 2026-10-14 price window (read-only) | replaces the Δ-method table (v3_table27.csv); also simulate the single-sig baseline with payout if feasible |
| **P5** | Gateway work, same day | `throughput` single core N = 1000: single-sig path, v2 3-of-3 path, v3 path (same run) | fixes the "different days" caveat in thesis Table 33 |
| **P6** | Sequential live throughput, v3 | 30 payments without pauses, sequential gateway, `ev_charging` | settlements per block / per second, latency; confirms the v2 limit holds for v3 |

Every CSV row records: profile, `merchant_location`, `tls`, `wifiPowersave`, `cpuGovernor`, commit on
both machines. After the day, run `scripts/verify_onchain.py` on every settlement (independent RPC).

**Hypotheses (predictions, not results):**
- P1/P2: settle and close gas equal `ev_charging` within calldata differences (≤ ~1 %), because the
  contract and Voucher are the same; latency differs from `ev_charging` by less than the CI.
- P3: over-rate and budget violations are stopped by the gateway, mismatches beyond tolerance by
  the attestor, a bad sensor signature by the buyer; no transaction is sent in any case.
- P4: simulated v3 settle gas within ±100 gas of the Δ-method estimate (77,848 / 77,836).

### G5. Analysis
- `experiments/analyze_v3_1.py`: per-profile tables, Welch tests vs `ev_charging`, gas comparison,
  violation table, P4–P6 tables. Output CSV/JSON in `experiments/analysis/v3_1_*`.

### G6. Report and tag
- `docs/report_v3_1.md` in Lithuanian, same rules as report_v3 (± = 95 % CI half-width, source file
  under every table, hypotheses stated as confirmed / not confirmed / not decided). Sections:
  1. What changed (G1–G3, commits).
  2. Profile table: scenario, unit, who attests the unit, limit used by the gateway, tested (P1–P3)
     or only analytical (fast lane via operator; direct V2V without an attestor: not supported, explain why).
  3. P1–P6 results.
  4. Updated values for thesis tables 30 and 33 (now simulated, not Δ-method).
  5. Updated security table rows for the new profiles.
  6. What to change in the thesis (by section; the thesis numbering is in
     docs/pakeitimai_v5 if present, otherwise list by topic).
  7. Open questions, honestly.
- Update README, replication guide, docs/measurements.md. Tag `results-v3.1`.

---

## D. PRIORITIES IF TIME RUNS SHORT

1. **Must:** G1 `toll` + P1/P3 for toll; P4 (cost simulation).
2. **Strongly preferred:** G3 `agent_compute` + P1/P3; G2 `sensor_data` + P1/P3.
3. **Preferred:** P2 for all profiles; P5; P6.

Out of scope: merchant on a separate physical device. The merchant service stays on the Pi as a
separate Linux user (`merchant_location = pi_separate_process`); the thesis states this as a limitation.
