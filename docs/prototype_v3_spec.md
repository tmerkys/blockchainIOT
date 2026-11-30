# Prototype v3: specification, experiments and report

This document is for a coding assistant (e.g., Claude Code) working in the `tmerkys/blockchainIOT` repository.
Author: Merkys Tunkevičius. Prepared 2026-11-30.

---

## A. PROMPT FOR THE CODING ASSISTANT (paste first)

```
You are working in the prototype repository of my master's thesis (blockchainIOT). Read the whole
file docs/prototype_v3_spec.md and execute it phase by phase (F0–F7) in the given order.

Rules:
1. Before changing anything, read the relevant code and confirm that the spec's assumptions about
   the code are correct. If something does not match (file names, functions, flow), STOP and tell
   me what does not match. Do not guess.
2. After each phase, stop and give a summary: what changed (files), which tests were added, whether
   all tests pass, what is still unclear. Start the next phase only after I confirm.
3. Do not modify or delete results-v1 / results-v2 data or tags. The old experiments must remain
   reproducible (legacy mode).
4. Never print, log or commit private keys (an AI-written script once printed the merchant key –
   this must not happen again). .env files are never committed.
5. Testnets only (Base Sepolia, Ethereum Sepolia). Mainnets are read-only.
6. No invented numbers. Every number in the report must come from a CSV/JSON file in the
   repository; cite the file. Predictions in this spec are hypotheses, not results.
7. Log every AI mistake we discover in docs/ai_errors.md (needed for thesis Appendix 11).
8. Keep the Co-Authored-By trailer in commit messages, as before.
9. Code, comments, commits and docs in English. Exception: the final report docs/report_v3.md is
   written in Lithuanian (see section E).
```

---

## B. CONTEXT

### B.1 Current state (results-v2)

- **Roles:** device, gateway, merchant, funder.
- **Where keys live now:**
  - device key: Pi keystore (generated on the Pi, never leaves it);
  - gateway key: PC `.env` (`GATEWAY_PRIVATE_KEY`), used in `gateway/relayer.py` (~line 251);
  - **merchant key: Pi `~/magis/.env`** (`MERCHANT_PRIVATE_KEY`), countersigned inside `device/run_tick.py` (~lines 208–225, `merchant_countersigner`);
  - exceptions: `demo/modes.py` (~245) and `experiments/concurrency.py` (~365) use the merchant key on the PC.
- **Contract:** `contracts/src/PaymentChannel.sol`, `VoucherLib.sol`. `_applyVoucher` checks 3 signatures, `deadline`, monotonicity, `nonce`, `cumulativeAmount <= deposit`. `close()` refunds the remainder only to `funder`.
- **Tests:** 55 Foundry tests (5 suites), `gateway/test_pipeline.py`.
- **Simulator:** kWh meter, 50 kW, 2 s ticks.

### B.2 Problems we are solving

1. **Device and merchant keys are on the same Pi.** A stolen Pi can sign a voucher up to the full deposit both as device and as merchant. Funds go to the merchant address, whose key is also stolen, so the deposit can be drained.
2. **The gateway checks only signatures**, not the service quantity (kWh is only inside the `serviceRef` hash).
3. **Pi ↔ gateway traffic is plain HTTP.** A third party can read it and forge a "settled" response.
4. **The scenario is too narrow** ("charging is one big payment"). We need to show that the primitive also fits other M2M micropayments.

### B.3 What we do NOT change

- The H2 logic (the gateway alone cannot move funds) stays. All 55 existing tests must pass (or be updated only because of the new `payout` field, with each change justified).
- The EIP-712 voucher struct (`Voucher`) does not change unless unavoidable. If it must change, stop and explain.

---

## C. IMPLEMENTATION PHASES

### F0. Setup
- New branch `v3-security`. Check that `forge test` (55/55) and the gateway tests pass.
- Record the baseline `settle()` gas (reference point: 77,217 on Base / 77,229 on Ethereum).
- **Acceptance:** all tests pass; a short summary of the code structure is written; the B.1 assumptions are confirmed (or refuted).

### F1. Separate payout address (`payout`)
**Goal:** the merchant signing key ≠ the address that receives the funds. Even if the signing key is stolen, funds only go to a pre-set address.

**Requirements:**
- New field `payout` (address, ≠ 0) in the `Channel` struct.
- `payout` is set when the channel is opened and **can never be changed** (no function changes it).
- `settle()` and `close()` send funds to `payout`, not to `merchant`.
- **Threat to close:** the funder must not be able to set `payout` to their own address without the merchant's consent. Recommended design: `open()` takes the merchant's EIP-712 signature over `OpenTerms(device, gateway, merchant, payout, chainId, contract)` and verifies it. If you find a simpler secure option, propose and justify it before implementing.
- Include `payout` in the `Settled` (and close) events.

**New Foundry tests (minimum):**
1. `settle` funds go to `payout`; the `merchant` address balance does not change.
2. `close` final amount goes to `payout`, remainder to `funder`.
3. `open` with `payout = 0` reverts.
4. `open` without valid merchant consent (or with a different `payout` than the merchant signed) reverts.
5. There is no way to change `payout` after `open` (test that any attempt fails / no such function exists).
6. **"Stolen Pi" scenario:** the attacker has BOTH the device and merchant keys, signs a voucher up to the full deposit; the gateway countersigns; funds land in `payout` (the legitimate merchant's cold wallet) and the attacker's address receives nothing.
7. All old tests pass.

**Acceptance:** tests pass; gas change for `settle()`/`open()`/`close()` recorded (see E1).

### F2. Service profile and policy check in the gateway
**Goal:** (a) the gateway checks not only signatures but also service plausibility or policy; (b) the same code fits several M2M scenarios.

**Requirements:**
- Config file `config/service_profiles.yaml` (or json) with profiles. Each profile has:
  - `id`, `unit` (kWh, km/segment, MB, request, reading);
  - `price_per_unit` (wei);
  - `serviceRef` fields (e.g., `sessionId‖units‖timestamp`);
  - `max_units_per_second` (physical / network / budget limit);
  - `max_amount_per_window` (optional, e.g., an agent's budget per N s);
  - `first_signer`: `buyer` or `seller`.
- **Important:** today the gateway sees only the `serviceRef` hash. The device's request to the gateway must also include the **plaintext service fields**. The gateway:
  1. recomputes `serviceRef` from the plaintext fields and checks it matches the voucher's `serviceRef`;
  2. checks `units` per time ≤ `max_units_per_second` (with a small tolerance for timing uncertainty);
  3. checks that the `cumulativeAmount` increase = `units × price` (± 1 unit for rounding);
  4. (if configured) checks the window budget.
- A rejected voucher returns HTTP 422 with a reason code (`implausible_rate`, `serviceRef_mismatch`, `budget_exceeded`, `amount_mismatch`) and **no transaction is sent**.
- The `ev_charging` profile reproduces current behaviour: 50 kW, 2 s ticks, ≤ 0.0278 kWh per tick.
- On the device side the simulator is chosen by profile.

**Tests:** one test per rejection reason; a positive test that a plausible voucher passes; the `ev_charging` profile yields the same `serviceRef` format as v2 (compatibility).

### F3. Merchant as a separate service with its own meter
**Goal:** the merchant is no longer part of the device program; it has its own measurement and countersigns only if the measurements agree.

**Requirements:**
- Turn `merchant/signer.py` into a separate FastAPI service (separate process, separate port).
- The merchant key lives only in the merchant service's `.env`/keystore. **Remove `MERCHANT_PRIVATE_KEY` from the device `.env` and from the main flow of `run_tick.py`.**
- The merchant has **its own meter simulator** (same profile, but an independent measurement with configurable noise, e.g., ±0.5%).
- Countersigning rule: sign only if `|units_device − units_merchant| ≤ tolerance` (configurable, e.g., 1%) and the voucher matches the merchant's own cumulative amount. Otherwise return a rejection with reason `meter_mismatch`.
- Flow (choose one, record the decision and reason in `docs/decisions.md`):
  - **(recommended)** Pi → gateway; gateway → merchant (requests countersignature); gateway → chain;
  - or Pi → merchant → Pi → gateway.
- Deployment: the merchant service may run on the same Pi (separate Linux user, file permissions 600) **or** on another device, **but never on the gateway PC**. The address is changed via config, without code changes.
- **Legacy mode:** flag `--legacy-merchant` that restores v2 behaviour (countersigning inside the Pi program), so old results can be reproduced.
- Fix `demo/modes.py` and `experiments/concurrency.py` so they clearly mark where the merchant key lives (variable/column in the CSV).

**Tests:** the merchant rejects a voucher on meter mismatch; signs on match; the device process no longer has access to the merchant key (test/check that the variable is absent from the device `.env`).

### F4. TLS on all links
**Requirements:**
- Generate an own CA (script `scripts/make_certs.sh`) and certificates for the gateway and merchant services. Private keys are never committed.
- TLS 1.3; uvicorn with `ssl_certfile`/`ssl_keyfile`.
- Clients (Pi → gateway, gateway → merchant) **pin** the CA/certificate (`verify=<path>`) and use a **persistent connection** (`requests.Session` or `httpx.Client` with keep-alive).
- **No fallback to HTTP:** if TLS fails, the payment does not happen and the error is logged.
- Optional: mTLS flag (`--mtls`) with a device client certificate.
- Add CSV columns `tls` (`off`/`tls`/`mtls`) and `tls_handshake_ms` for the first request.

**Tests:** a client with a wrong certificate cannot connect; an HTTP request to the TLS port is rejected; legacy HTTP mode only works with an explicit flag.

### F5. Signed gateway response
**Goal:** the device can verify that the "settled" confirmation really came from the channel's gateway.

**Requirements:**
- The gateway response includes an EIP-712 struct `SettlementReceipt(channel, nonce, cumulativeAmount, txHash, chainId)` and its signature with the gateway key.
- The device checks that the signer = the channel's `gateway` address and that `nonce`/`cumulativeAmount` match the voucher it sent.
- Invalid signature → the device marks the tick as unconfirmed (and logs it).
- Add CSV column `t_receipt_verify_ms`.
- **Note for the report:** this protects against a third party, but not against a lying gateway itself (that would need independent on-chain verification). Optionally implement `scripts/verify_onchain.py`, which checks the `txHash` and the channel's `paid` via a different RPC node (funder-side check).

**Tests:** a forged response (different key) is detected; a response with a different `nonce` is detected.

### F6. New service profiles
Implement three profiles via the F2 mechanism:

1. **`toll`** (road tolls): unit = road segment (e.g., 100 m or 1 km); `max_units_per_second` from maximum speed (e.g., 130 km/h); `serviceRef = hash(sessionId‖segmentId‖timestamp)`. Same scenario as Kurt et al. (2021) and LNGate2, so it allows direct comparison.
2. **`sensor_data`** (sensor sells data): `first_signer = seller`; the sensor (merchant role) builds and signs the voucher together with the reading, the buyer (device role) countersigns; `serviceRef = hash(reading‖towerId‖timestamp)`; requires F1 `payout`. The buyer checks the sensor's signature on the data before countersigning.
3. **`agent_compute`** (AI agent buys compute): a script-agent in the device role sends requests to an "edge server" (simulated) and pays per request; gateway policy: `max_amount_per_window` (budget). Deposit = absolute budget cap.

For each profile: one local integration test (anvil) and one short session on Base Sepolia (see E6).

### F7. Documentation and tag
- Update `README`, `.env.example` (no merchant key on the device side), the replication guide (`docs/`), `docs/measurements.md` (new M entries).
- Add a setup script (e.g. `scripts/setup_contracts_lib.sh`) that installs **forge-std 1.16.2** and
  **OpenZeppelin 5.7.0** into `contracts/lib/`, so a fresh clone of `results-v3` builds without manual
  steps. `contracts/lib/` is gitignored and not a submodule, so today neither results-v1 nor results-v2
  builds from a clean clone (see `docs/measurements.md`, "Reproducibility check"). The script should pin
  exact versions (tags/commits), and the replication guide should say to run it first; ideally it also
  verifies the build reproduces the deployed runtime bytecode (immutables + metadata masked).
- Tag `results-v3` after all experiments.

---

## D. EXPERIMENTS

General rules (as in v2): controlled configuration (WiFi power saving off, `performance` governor); every CSV row records `wifiPowersave`, `cpuGovernor`, code version, `tls`, `merchant_location` (`pi_inproc` / `pi_separate_process` / `other_host`), profile. Statistics: mean ± 95% CI, median, Welch's t-test for differences. RPC: the same node across all compared sessions.

| ID | What | How | Output |
|---|---|---|---|
| **E1** | `payout` gas cost | Foundry gas report + `eth_simulateV1` on mainnet state (as in v2); 2–3 real transactions on Base Sepolia as a check | Table: `open`, `settle`, `close` gas v2 vs v3, Δ and Δ%, cost in EUR (same-day price methodology) |
| **E2** | Latency ablation | Base Sepolia, WiFi, controlled, n = 30 per variant: **V0** legacy v2; **V1** + separate merchant; **V2** + TLS; **V3** + signed response (= full v3) | Latency breakdown by component (as Fig. 3) with new components: `t_merchant_rtt`, `tls_handshake_ms` (first request only), `t_receipt_verify_ms` |
| **E3** | Channel mode | 200 ticks in a channel, v2 vs v3 | Per-voucher latency without on-chain settlement (relative change will be largest here – report both absolute and relative) |
| **E4** | Security attacks | Local (anvil) + live on Base Sepolia where meaningful | Table like thesis Table 28: case, test, where rejected (contract / gateway / merchant / device), reason. Cases: (a) stolen Pi with both keys → funds only to `payout`; (b) attempt to change `payout`; (c) implausible quantity; (d) `serviceRef` mismatch; (e) meter mismatch; (f) forged gateway response; (g) HTTP request to TLS port / wrong certificate; (h) agent budget exceeded |
| **E5** | Gateway throughput | As in v2 (`throughput_gateway`, single core, N = 1000): v2 vs v3 (policy check + response signing + merchant request, separately and combined) | ms per voucher and vouchers/s; compare with v2's 19.00 ms / 53 vouchers/s |
| **E6** | Profiles | One session each on Base Sepolia: `toll`, `sensor_data`, `agent_compute` (e.g., 50 ticks) | Correctness; latency; whether policy rejects violations; gas (should match `ev_charging`, since the contract is the same – this is what we verify) |
| **E7** (optional) | Merchant on another device | If a second device is available (not the gateway PC): V3 with `merchant_location=other_host`, n = 30 | Cost of a real network hop |

**Hypotheses (predictions, not results – to be verified):**
- E1: `settle()` gas increases slightly (a few thousand gas, ~ +3%).
- E2: full v3 adds roughly +20–40 ms to ~1,000 ms (2–4%); TLS with keep-alive < 1 ms per voucher, handshake only on the first request.
- E3: large relative change, absolute change of tens of ms (≪ 2 s tick).
- E5: gateway work per voucher increases by ~5 ms (≈ −20% vouchers/s per core); the practical limit is still RPC.
- E6: gas for all profiles matches `ev_charging` (± calldata differences).

---

## E. REPORT

After the experiments, the assistant writes `docs/report_v3.md` **in Lithuanian** (it goes into the thesis), using only data from repository files (each table cites its source file). Structure:

1. **What changed and why** (one paragraph per phase F1–F6; link to the commit).
2. **Key and role placement v2 vs v3** (table: key, where it lives, who signs with it, what an attacker can do if it is stolen).
3. **E1–E7 result tables** with a 1–2 sentence interpretation each; state clearly whether each hypothesis was confirmed.
4. **Updated security table** (like Table 28) with the new cases.
5. **Threat-model table "what it solves / what it does not"**: TLS, signed response, `payout`, plausibility check, merchant meter; unsolved: relay, lying gateway (except via `verify_onchain`), oracle within plausible limits, keys physically on one device (if the merchant stayed on the Pi).
6. **Profile compatibility table**: scenario, unit, who attests the unit, whether tested (E6) or only analytical (fast lane via operator; direct V2V – no).
7. **Economic viability table**: minimum tick value such that the fee ≤ 1%, for (a) `settle` per tick, (b) a channel with 200 ticks – using v3 gas values.
8. **What to change in the thesis** (list by section):
   - 3.2 architecture (roles, `payout`, merchant meter, flow);
   - 3.x hardware (where the merchant runs);
   - 4.x new tables (E1–E6);
   - 4.7 security (new cases);
   - limitations (remaining threats, PoC simplifications, Pi ≠ microcontroller);
   - Appendix 4 (fix the statement about the merchant key in the `.env` file);
   - Appendix 11 (AI mistakes from `docs/ai_errors.md`).
9. **Open questions and what did not work** (honestly).

---

## F. PRIORITIES IF TIME RUNS SHORT

1. **Must:** F1 (`payout`) + E1 + E4(a,b); F2 (plausibility check for the `ev_charging` profile) + E4(c,d).
2. **Strongly preferred:** F3 (separate merchant with meter) + E2(V0–V1) + E4(e).
3. **Preferred:** F4 + F5 + E2(V2–V3) + E4(f,g).
4. **If time remains:** F6 (`toll` first, then `sensor_data`, then `agent_compute`) + E6; E5; E7.
