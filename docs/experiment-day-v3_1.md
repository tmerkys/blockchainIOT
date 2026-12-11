# Experiment day v3.1 (G4): plan P1–P6

Plan for the v3.1 G4 experiment day (results in `docs/report_v3_1.md`). **Run live on 2026-12-02** (P1 → P6 → closes → P2 → P3, 45 P3 trials
after the author's additions; results in `docs/report_v3_1.md`, log in `docs/measurements.md`). The text below
is the plan as written before the day, kept unchanged apart from this note. Numbers below
come from files in the repo (cited); everything else is a plan or a hypothesis. Branch `v3.1-profiles`.

## 0. Fixed conditions (every live session)

- Base Sepolia, the v3 contract `0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8` for every profile (G1–G3: same
  contract, same Voucher). One RPC node for all sessions: the repo `.env` `RPC_URL`.
- Controlled WiFi configuration: Pi WiFi power saving **off**, CPU governor **performance**, chrony checked on
  both machines (offset logged in `docs/measurements.md`).
- Merchant role on the Pi as user `merchant` (`merchant_location = pi_separate_process`), mTLS gateway →
  merchant, TLS device → gateway, receipts on (the full v3 path).
- Four gateway + merchant pairs side by side, one per profile; only one profile is active per trial and
  every CSV row lists the idle pairs (author, G0 answer):

  | profile (id in every CSV row) | gateway (PC) | merchant role (Pi) | unit, price | role of the merchant |
  |---|---|---|---|---|
  | `ev_charging_scaled` (control) | :8020 | `iotpay-merchant` :8100 | mWh, 1.4e12 wei/kWh | charger operator |
  | `toll_scaled` | :8021 | `iotpay-merchant@toll` :8110 | segment, 4e10 wei | toll operator |
  | `sensor_data` | :8022 | `iotpay-merchant@sensor` :8120 | reading, 1e12 wei | the sensor (seller-first) |
  | `agent_compute` | :8023 | `iotpay-merchant@agent` :8130 | request, 1e12 wei | edge server |

  Prices are as approved; see decision D1 (scaled sensor/agent prices for the live runs).
- Every CSV row records: `profile`, `merchant_location`, `tls`, `wifiPowersave`, `cpuGovernor`, the commit on
  the PC and on the Pi, `idle_pairs`. Never anything in parallel.
- Rule 11: before every live block, `python experiments/preflight_v3_1.py --block <P>` (read-only) must pass;
  it reads both balances, the gas price and the GasPriceOracle L1 fee and writes a dated JSON to
  `experiments/results/`. The runners also get a `--max-spend-wei` guard that stops opening/settling when the
  block's projected spend is reached (lesson of `docs/ai_errors.md` #31).

## 1. Blocks, n per cell, run order

| Order | Block | What | n per cell | Live txs | Approx. wall time |
|---|---|---|---|---|---|
| 1 | **P4** | Mainnet cost simulation, v3 contract + single-sig baseline, at the 2026-10-14 reference blocks (read-only) | one simulation per chain (lifecycle as `experiments/costs.py`) | none | 5 min |
| 2 | **P5** | Gateway work, one core, N = 1000, single-sig path, v2 3-of-3 path, v3 path, **same run** | 1000 vouchers per path | none | 5 min |
| 3 | **P1** | Settlement per tick, full v3 path | **30 per profile** (4 profiles = 120); interleaved in blocks of 3 runs, profile order per round seeded random (10 rounds) | 4 opens, 120 settles, 4 closes | ~25 min |
| 4 | **P6** | Sequential live throughput, ev_charging_scaled, sequential gateway | 30 payments without pauses | 1 open, 30 settles, 1 close | ~5 min |
| 5 | **P2** | Channel mode: 50 held ticks then one `close()` per profile | 50 ticks × 4 profiles, 1 close each | 4 opens, 4 closes | ~15 min |
| 6 | **P3** | Violations live, fresh channel per trial, hold path | 3 repetitions per case (cases in §3) | 36 opens | ~60 min |
| 7 | after | `scripts/verify_onchain.py` on every settlement (independent RPC) | all P1/P2/P6 txs | none | 5 min |

Why this order: P4 and P5 need no Pi and no testnet ETH. P1 comes first among the live blocks because it is
the spec's "must" for toll and the cost-critical one; P6 follows on the same warm stack; P2 and P3 use the hold
path and only pay for opens. Priority if time runs short (spec §D): P4, P1 (toll at least), P3 (toll); then
P1/P3 for agent and sensor; then P2, P5, P6.

## 2. Per block

**P4.** `experiments/costs.py` currently simulates at `latest` and samples prices over the 24 h before the
run. P4 needs a variant that uses the **2026-10-14 reference blocks** recorded in
`experiments/analysis/costs_2026-10-14.json` as its head: Ethereum 26,192,178 and Base 52,604,441 (timestamps
2026-10-14 17:16:35 / 17:17:09 UTC; prices taken 17:16:40 UTC). Node check (2026-12-02, read-only;
`experiments/p4_node_check.py`, result `experiments/results/p4_node_check_20261202T001035Z.json`):

| chain | endpoint | state at the reference block | `eth_simulateV1` at it | check that it is real state |
|---|---|---|---|---|
| Ethereum | ethereum-rpc.publicnode.com (used on 2026-10-14) | refused: "Archive requests require a personal token" | refused (historical state not available) | — |
| Ethereum | **eth.drpc.org** | OK | OK (simulates block 26,192,179) | WETH balance 2,208,988.29 ETH at ref vs 2,191,486.26 at ref − 5000 vs 2,342,499.19 latest |
| Base | **mainnet.base.org** (used on 2026-10-14) | OK | OK (block 52,604,442) | `GasPriceOracle.l1BaseFee` 235,034,758 wei at ref vs 65,059,712 latest |
| Base | base-rpc.publicnode.com, base.drpc.org | OK | OK | same `l1BaseFee` value at ref on all three |

So **no archive subscription is needed**: Ethereum via eth.drpc.org (public, no key), Base via
mainnet.base.org as on 2026-10-14. Mainnet stays read-only (`eth_simulateV1`, `eth_call`, `eth_feeHistory`).
To build: `costs.py --at-block eth=26192178,base=52604441 --eth-rpc https://eth.drpc.org` (fee history and
L1-fee samples ending at those blocks, simulation at them), outputs `experiments/analysis/v3_1_p4_*.{csv,json}`;
`costs_2026-10-14.*` and `v3_table27.csv` are never overwritten. Also the single-sig baseline with payout if
feasible (spec). Hypothesis (spec): simulated v3 settle within ±100 gas of 77,848 (Ethereum) / 77,836 (Base),
the Δ-method values in `experiments/analysis/v3_table27.csv`.

**P5.** A new entry point (`experiments/p5_throughput.py`) calls the existing `throughput.gateway()` (single-sig
vs v2 3-of-3) and `throughput.gateway_v3()` (v3 path) in one process, N = 1000, and writes
`experiments/analysis/v3_1_p5_*.csv`. `throughput.py --part gateway` must NOT be used: it overwrites the
results-v2 file `throughput_gateway.csv` (rule 3). Fixes the "different days" caveat of the gateway work per
payment table.

**P1.** Per round: a seeded random order of the 4 profiles, 3 runs per profile (`run_batch`-style: random gap
2–4 s, settle per tick). ev/toll/agent: `device/run_batch.py` with the profile's overlay (SERVICE_PROFILE,
CHANNEL_ADDRESS, GATEWAY_URL). sensor_data: the buyer runner (to build, §5), with the same JSON-line format plus
`offer_ms`, `t_reading_verify_ms`, and latency **both** from the offer request (t4 − t0) and from the voucher
POST (t4 − t_send) (author, G2). Output: latency and components per profile, settle gas per profile from
receipts, Welch tests vs ev_charging_scaled. Channels: one per profile, closed at the end of the block (the
close refunds the unused deposit). Hypotheses (spec): settle gas equal to ev within calldata differences
(≤ ~1 %); latency differs from ev by less than the CI for toll and agent; sensor_data from the offer request is
expected to be longer (two round trips, three extra signature operations; decisions.md G2) — reported from
both starting points.

**P6.** `device/run_load.py`, one device, gap 0, 30 payments, sequential gateway (`GATEWAY_PIPELINE=0`),
ev_charging_scaled. Settlements per block and per second, latency; confirms the v2 limit holds for v3.

**P2.** One channel per profile: 50 ticks on the hold path, then `close()` with the last held voucher.
ev/toll/agent: `device/run_channel.py` (profile overlay); sensor_data: the buyer runner in hold mode + close.
Output: close gas, gas per tick, device time per tick, rejections.

## 3. P3 cases (fresh channel per trial, 3 repetitions each, hold path, `paid = 0` checked afterwards)

Every over-claim is sized against BOTH the gateway's bucket and the attestor's allowance before it is run
(`docs/ai_errors.md` #18, #34, #39). Expected layer = hypothesis.

| profile | case | how | expected layer, code |
|---|---|---|---|
| toll_scaled | over-rate, fresh channel | 160 km/h from the first segment until refused; report time to `implausible_rate` | gateway, `implausible_rate` (unit level: ≈ 13.5 s) |
| toll_scaled | over-rate, full bucket | one honest segment, idle ≥ 40 s, then 160 km/h until refused | gateway (unit level: ≈ 121.5 s) |
| toll_scaled | +8 % vs operator | honest to ~60 segments (≈ 4 min), then claim +8 % (≈ +4.8 vs allowance 1 + 4.4 % ≈ 3.6) | operator, `meter_mismatch` |
| toll_scaled | +30 % vs operator | honest to ~10 segments, then +30 % (+3 vs ≈ 1.4) | operator, `meter_mismatch` |
| agent_compute | over-rate | 2 requests/s until refused | gateway, `implausible_rate` |
| agent_compute | +8 % vs edge server | honest to ~25 requests, then +8 % (+2 vs allowance 1) | edge server, `meter_mismatch` |
| agent_compute | +30 % vs edge server | honest to ~10 requests, then +30 % (+3 vs 1) | edge server, `meter_mismatch` |
| agent_compute | budget exceeded | 0.9 requests/s (under the 1/s limit) until refused (≈ 44 s at 40 per 60 s) | gateway, `budget_exceeded` |
| sensor_data | over-rate | readings faster than 1 per 2 s (dishonest sensor, see D2) | gateway, `implausible_rate` |
| sensor_data | +8 % / +30 % count vs buyer | the sensor counts more readings than delivered (D2) | buyer, `count_mismatch` |
| sensor_data | bad sensor signature | reading signed by another key (D2) | buyer, `bad_sensor_signature` |

36 channels (12 per profile). Report the layer that refused, the code, the time to refusal for over-rate, and
`paid = 0` on chain. ev_charging is not repeated (v3 `E4` live fresh-channel sweep, `report_v3.md`).

## 4. Cost estimate per block (rule 11)

Source: `experiments/results/preflight_v3_1_20261202T000818Z.json` (read 2026-12-02 00:08 UTC). Funder and
gateway are **one account**, balance **0.011584 ETH**; gas price 6,000,000 wei; GasPriceOracle L1 fee for a
settle-sized signed tx 1.43e12 wei (`getL1Fee`), upper bound 8.56e12 wei. Per-tx estimate = v3 L2 gas
(`experiments/costs.py`, E1) × gas price × 1.5 + the L1 fee **upper bound**.

| Block | opens / settles / closes | fees (ETH) | deposits (ETH) | deposits come back? | 50 % test |
|---|---|---|---|---|---|
| P1 | 4 / 120 / 4 | 0.001180 | 0.000301 | spent part to payout; rest refunded at close | OK |
| P2 | 4 / 0 / 4 | 0.000069 | 0.000502 | same | OK |
| P3 | 36 / 0 / 0 | 0.000267 | **0.002938** | **no** (hold only, no close: locked) | OK |
| P4, P5 | 0 | 0 | 0 | – | – |
| P6 | 1 / 30 / 1 | 0.000294 | 0.000005 | refunded at close | OK |
| **total** | 45 / 150 / 9 | **0.001810** | 0.003746 | | 0.005556 = 48 % of the balance if nothing were refunded |

What-if at 1/100 of the sensor_data / agent_compute price (`..._20261202T000822Z.json`, `--price-divisor 100`):
P3 locked deposits 0.000086 ETH, P1 0.000012, P2 0.000019; fees unchanged.

Caveats: the L1 fee varied ≈ 15× within one day on 2026-12-01 (`docs/ai_errors.md` #31: up to 2.5e13 per
settle), above today's upper bound, so P1 could cost up to ≈ 3× the figure. That is why the pre-flight runs
again immediately before each block and the runners stop at `--max-spend-wei`.

## 5. To build before the day (after this plan is approved; none of it exists yet)

1. `experiments/p1_stack.py`: the 4 gateways (ports 8020–8023, `GATEWAY_SERVICE_PROFILE`, `MERCHANT_URL`,
   `MERCHANT_ADDRESS` per pair), `provision` (one channel per profile per block, consent from each merchant's
   `/consent`, deposits from the pre-flight), `start | status | stop`, `idle_pairs` per row.
2. `device/run_buyer.py`: the sensor_data buyer batch on the Pi (settle per reading, or hold + close), same JSON
   lines as `run_batch.py` plus the G2 timing fields; pins `SENSOR_ADDRESS`.
3. `experiments/runner_v3_1.py`: P1 interleaving (seeded order, blocks of 3), per-profile overlays over SSH,
   the required CSV columns, `--max-spend-wei`.
4. P2 via `device/run_channel.py` (toll/agent already work through `meter_for`) and the buyer runner.
5. `experiments/p3_violations.py`: the §3 cases, fresh channel per trial, time to refusal, `paid = 0` check.
6. `costs.py --at-block/--eth-rpc` (P4) and `experiments/p5_throughput.py` (P5), new output files only.
7. Pi: `cd ~/iotpay && sudo sh deploy/setup_v3_1_merchants.sh` (adds the three merchant-role services with
   their own keys, `deploy/merchant@.service`; prints addresses only). The PC gateways and the buyer's
   `SENSOR_ADDRESS` take those addresses.

## 6. Pre-flight checklist (each live block)

- [ ] Same commit on PC and Pi (`git rev-parse HEAD` both); merchant code in `/opt/iotpay-merchant/app` updated.
- [ ] Pi: governor `performance`, WiFi power save `disable` (nmcli 2), no `tc` qdisc other than the default on
      `wlan0`, nothing else running.
- [ ] chrony on both, offset logged.
- [ ] `systemctl is-active` for `iotpay-merchant`, `iotpay-merchant@{toll,sensor,agent}`; each `/health` from the
      PC over mTLS shows the expected profile and merchant address.
- [ ] `p1_stack.py status`: 4 gateways `ok`, `merchantLink` mTLS, the v3 contract, submit on.
- [ ] `preflight_v3_1.py --block <P>` passes; JSON file noted in `docs/measurements.md`.
- [ ] Channels of the block opened and recorded (addresses only); deposits as planned.
- [ ] Note: restarting a merchant service resets its in-memory channel state (`docs/decisions.md`); restart
      only before a block, never inside one.
- [ ] After the block: `docs/measurements.md` entry (date, commits, conditions, files, spend).

## 7. Decisions needed from the author

- **D1. Scaled sensor/agent prices for the live runs?** At the approved 1e12 wei per unit, P3 locks
  0.002938 ETH in channels that are never closed. Proposal: `sensor_data_scaled` and `agent_compute_scaled`
  (price / 100, agent budget scaled the same way, "scaled" in the id and every CSV row, like `toll_scaled`);
  P3 locked deposits then 0.000086 ETH. The unit-level and anvil results stay on the unscaled profiles.
- **D2. Sensor-side violations in P3** need a dishonest sensor (fast readings, over-counting, wrong signing
  key). Proposal: a fourth merchant-role instance `iotpay-merchant@sensorfault` (:8121) with its OWN throwaway
  key and a fault mode that only that instance accepts (`MERCHANT_SENSOR_FAULT`, recorded in every response
  and CSV row), on its own gateway and channels; the honest sensor service never gets a fault switch.
  Alternative: keep those three sensor cases at unit/anvil level only (already tested) and run P3 live for toll
  and agent.
- **D3.** ev_charging not repeated in P3 (v3 E4 live fresh-channel sweep covers it). Confirm.
- **D4.** P3 deposits are left locked (no close per trial; closing 36 channels would cost ≈ 36 × the close fee).
  Confirm.
