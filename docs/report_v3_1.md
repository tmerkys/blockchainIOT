# Prototype v3.1 report: service profiles, experiment day and results

Prepared 2026-12-02 for the v3.1 experiments (task G6; decisions in `docs/decisions.md`). Branch `v3.1-profiles`. Experiment
day: 2026-12-02. The live blocks ran on Base Sepolia through a single RPC node (publicnode). P4 and P5
did not use the live network. All numbers are taken from repository files, and each table names its
source. Numbers are written with a decimal comma.

**The “±” notation** means the same as in `docs/report_v3.md`: “mean ± h” is the **half-width of the 95 % confidence
interval** from Student's t distribution, h = t(0,975; n−1) · SD / √n. The standard deviation
(SD) is given in a separate column.

**Hypotheses** are rated as *confirmed*, *not confirmed* or *unresolved*. Each hypothesis
was stated in the specification before the measurement.

**Code state.** All live rows were produced with the PC on `c41` plus uncommitted changes
(in the rows – `c41-dirty`), and the Pi on `c41` with the same files. The code hash of the
`device/ shared/ config/ merchant/` directories was the same on both machines – `c9a707b97a417d19`;
it was checked before each block. The uncommitted changes are in the section 9 list. **The `results-v3.1`
tag was not created** (on the author's instruction): it should be placed on the commit that contains these files.

---

## 1. What changed (G1–G3) and why

The contract and the `Voucher` structure **did not change**. All profiles use the same v3 contract
`0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8`. A profile differs only in its unit, price, `serviceRef`
formula, who attests the unit, and the gateway limits (`config/service_profiles.json`).

- **G1 – `toll` (road tolls)** (`c36`, `c37`). The on-board unit (OBU) pays for each
  100 m segment. `serviceRef = keccak(session ‖ segment count ‖ time)`. The operator counts
  segments with its own meter (±2 %), and the gateway limits the speed to 130 km/h (0,3611 segments/s). The operator
  allows a tolerance of 4,4 % + 1 whole segment.
- **G2 – `sensor_data` (a sensor sells readings)** (`c37`, `c38`). This is the first “seller
  first” (`first_signer = seller`) profile. The sensor signs the reading, builds the voucher and signs it.
  The buyer checks the reading and the voucher and only then countersigns. A channel can hold only one
  unpaid offer at a time. Gateway limit – 1 reading per 2 s.
- **G3 – `agent_compute` (an AI agent buys compute)** (`c39`). The agent pays for each
  request, and the edge server counts them exactly: tolerance 0 % + 1 request. The gateway limits to
  1 request/s and applies a budget: 40 requests per sliding 60 s window.
- **G4 tooling** (`c40`, `c41` and uncommitted changes): the P1–P6 runners, the P4 cost simulation
  at the 2026-10-14 blocks, P5 throughput.
  - Experiment-day decisions D1–D4 (`docs/decisions.md`, “v3.1 G4”):
    - D1 – sensor and agent prices divided by 100 (`*_scaled`);
    - D2 – the dishonest sensor `iotpay-merchant@sensorfault` with a separate one-time key;
    - D3 – ev_charging P3 is not repeated;
    - D4 – the P3 deposits stay locked, and `paid = 0` is checked on chain.
  - Fixed an attestor bug found in the dress rehearsal (section 8.3, #46).

---

## 2. Profile table

| Scenario (profile) | Unit | Who attests the unit | Gateway limit | Attestor tolerance | Status |
|---|---|---|---|---|---|
| EV charging (`ev_charging_scaled`, control) | mWh | station meter (±0,5 %) | the profile's maximum power (50 kW with ±5 % fluctuation), token bucket 30 s | 1,1 % + 0,25 s | **tested**: v3 E2–E4, v3.1 P1, P2, P6 |
| Road tolls (`toll_scaled`) | 100 m segment | road operator (own meter, ±2 %) | 0,3611 segments/s (130 km/h), bucket 30 s | 4,4 % + 1 segment | **tested**: P1, P2, P3 |
| Sensor data (`sensor_data_scaled`) | reading | merchant = the sensor (signs the reading); the buyer checks the reading and the count | 0,5 readings/s, bucket 30 s | – (checked by the buyer: `count_mismatch`, `bad_sensor_signature`) | **tested**: P1, P2, P3 (dishonest sensor – a separate instance, D2) |
| AI agent (`agent_compute_scaled`) | request | edge server (exact count) | 1 request/s, bucket 30 s; budget 40 requests / 60 s | 0 % + 1 request | **tested**: P1, P2, P3 |
| “Fast lane” through an operator | segment / access | operator | as `toll` | as `toll` | analytical only (same model as `toll`, not measured) |
| Direct V2V without an operator | – | none | – | – | **not supported**: the 3-of-3 model needs a third signer, independent of the device, that measures the unit. Without one nobody confirms the quantity, so only the gateway's plausibility limit would remain (section 2, P3 “attestor agrees”) |

Source: `config/service_profiles.json`, `docs/decisions.md` (G1–G3).

The live blocks used the `*_scaled` profiles: the `toll` price divided by 100 (4e10 wei/segment), and
the `sensor_data` and `agent_compute` prices – also by 100 (1e10 wei, D1). Everything else matches the
unscaled profiles. So the **gas** results also hold for the unscaled profiles, while the wei amounts
cannot be presented as real prices.

---

## 3. Results

### Conditions (for all live blocks)

- **Pi and network.** Pi: governor `performance`, WiFi power saving off, `wlan0` queue
  `fq_codel` (no netem), route to the PC over `wlan0`. Pi chrony synchronised with time.cloudflare.com
  (≤ 0,12 ms). Checked before each block: `experiments/results/g4_check_P{1,6,2,3}_*.json`, all
  PASS.
- **Clock difference** Pi − PC (at the lowest RTT) was between −42,1 and −52,0 ms. As
  before, `latency_ms` is measured on the Pi clock alone, and the component decomposition uses each
  row's `clock_offset_ms`.
- **Gateways and merchants.** The gateways ran on PC ports :8020–:8024. The device connected to the gateway over
  TLS, and the gateway to the merchant over mTLS. The merchant services ran on the Pi as separate Linux users
  (`merchant_location = pi_separate_process`). Receipts on.
- **Order and spending.** The blocks ran sequentially, never in parallel: P1 → P6 → closes → P2 →
  P3 → on-chain check. Each row's `idle_pairs` lists the other gateway and
  merchant pair processes running at the time. Rule 11 (`preflight_v3_1_*.json` before each block) never
  stopped a block.
- **The STOP rules did not fire:** no block had more than 2 refused honest vouchers, no
  honest trial failed, and the `results-v1/v2/v3` files are unchanged.

**Spending.** One account is both the funder and the gateway. Its balance went from
11 584 030 371 378 588 wei to 10 437 033 333 940 721 wei, i.e. it fell by **0,001147 ETH (9,9 %)**. This
decrease consists of:

- fees – 939 269 309 437 867 wei;
- payouts to the merchants' `payout` – 9 727 728 000 000 wei;
- locked P3 deposits – 198 000 000 000 000 wei.

The sum matches to 0 wei. Sources: `experiments/results/preflight_v3_1_P1_20261202T054415Z.json`,
`preflight_v3_1_after_g4_20261202T065600Z.json`, `docs/measurements.md`.

**Independent on-chain check** (base-sepolia.g.alchemy.com, a node the gateway does not use):

| What was checked | Result |
|---|---|
| P1 settlements | 120/120 confirmed |
| P6 settlements | 30/30 confirmed |
| Closes (P1, P6, P2) | 9/9 confirmed |
| P3 channels | 45/45 with `paid = 0`, `nonce = 0`, open |

Sources: `experiments/results/v31_verify_onchain_20261202T065458Z.txt`,
`v31_P3_verify_20261202T065334Z.json`.

### P1 – a settlement per tick, four profiles

Each profile had n = 30 settlements. There were 10 rounds of 3 settlements per profile,
and the profile order in each round was chosen at random (seed 2026120201). Each profile had
one channel with 10 sessions. Result: **120/120 settled, 0 refused.**

**Table P1-1. Latency, ms (t0 Pi → t4 receipt)**

| Profile | Measure | n | Mean | SD | ± | 95 % CI | Median |
|---|---|---|---|---|---|---|---|
| `ev_charging_scaled` (control) | latency_ms | 30 | 943,5 | 89,4 | 33,4 | [910,1; 976,9] | 964,4 |
| `toll_scaled` | latency_ms | 30 | 952,9 | 70,7 | 26,4 | [926,5; 979,3] | 965,5 |
| `agent_compute_scaled` | latency_ms | 30 | 949,8 | 77,5 | 28,9 | [920,9; 978,7] | 978,6 |
| `sensor_data_scaled` | from the offer request | 30 | 1 040,0 | 84,6 | 31,6 | [1 008,5; 1 071,6] | 1 060,0 |
| `sensor_data_scaled` | from the voucher POST | 30 | 918,3 | 71,2 | 26,6 | [891,8; 944,9] | 936,6 |

Source: `experiments/analysis/v3_1_p1_latency.csv`, plot `v3_1_p1_latency.png`. Raw
data: `experiments/results/v31_P1_20261202T054434Z.csv`.

**Table P1-2. Welch t tests, compared with `ev_charging_scaled` (difference = profile − ev)**

| Profile | Measure | Difference | 95 % CI of the difference | t | df | p |
|---|---|---|---|---|---|---|
| toll | latency_ms | +9,4 ms | [−32,3; +51,1] | 0,45 | 55,1 | 0,65 |
| agent | latency_ms | +6,3 ms | [−36,9; +49,6] | 0,29 | 56,8 | 0,77 |
| sensor (from the offer) | latency_ms | +96,6 ms | [+51,6; +141,6] | 4,30 | 57,8 | 6,7·10⁻⁵ |
| toll | settle gas (nonce > 1) | −12,4 | [−20,6; −4,2] | −3,02 | 56,0 | 0,004 |
| agent | settle gas (nonce > 1) | −14,5 | [−21,8; −7,1] | −3,95 | 52,4 | 0,0002 |
| sensor | settle gas (nonce > 1) | −12,8 | [−19,8; −5,8] | −3,68 | 48,5 | 0,0006 |

Source: `experiments/analysis/v3_1_p1_welch.csv`. It also holds the gas tests including the first settlement of
the channel. They are uninformative, because the first settlement (≈ 112 k gas) dominates the mean.

**Table P1-3. Components, means, ms**

| Profile | Signing (Pi) | Network Pi → gateway | Merchant (mTLS, countersigning) | Gateway up to broadcast | Chain (t4 − t3) | Receipt check (Pi) | Offer / reading check |
|---|---|---|---|---|---|---|---|
| ev | 14,0 | 11,8 | 27,4 | 698,2 | 219,4 | 19,7 | – |
| toll | 14,2 | 13,4 | 26,5 | 698,4 | 226,9 | 19,7 | – |
| agent | 14,2 | 13,3 | 27,2 | 711,1 | 211,1 | 19,9 | – |
| sensor | 13,2 | 12,5 | – (seller first) | 669,5 | 236,3 | 19,7 | 67,8 / 40,4 |

Source: `experiments/analysis/v3_1_p1_components.csv`.

**Table P1-4. `settle` gas (live receipts)**

| Profile | First in the channel | Later (n = 29): mean [min–max] | Fee each, median, wei (testnet) |
|---|---|---|---|
| ev | 112 145 | 77 948,3 [77 909–77 969] | 4,98·10¹² |
| toll | 112 121 | 77 935,9 [77 885–77 957] | 4,73·10¹² |
| agent | 112 145 | 77 933,8 [77 897–77 945] | 4,73·10¹² |
| sensor | 112 145 | 77 935,5 [77 921–77 945] | 4,90·10¹² |

Source: `experiments/analysis/v3_1_p1_gas.csv`. The fee is mostly the L1 data fee
(median 4,25–4,43·10¹² wei).

**Hypothesis P1 (gas equal to ev ± ~1 %): confirmed.**
- The difference for later settlements is 12–14 gas, i.e. 0,02 %. It is statistically significant (p ≤ 0,004),
  but nowhere near the 1 % bound.
- Likely cause – calldata bytes: a zero byte costs 4 gas, a non-zero one 16. The ev
  `cumulativeAmount` is larger, so it has fewer zero bytes. This is an explanation, not a measurement.

**Hypothesis P1 (latency differs from ev by less than the CI): confirmed for toll and agent.** The 95 % CIs of both differences
contain 0.

**sensor_data.**
- From the offer request sensor_data is +96,6 ms slower. This **matches the expectation**: it additionally
  needs two network round trips and three signature operations. Of this, the offer takes 67,8 ms and the reading
  check on the Pi 40,4 ms.
- From the voucher POST the sensor mean is 918,3 ms. This measure is not compared with ev, because they start at different
  points of the flow.

**Comparison with v3.**
- The control (ev) mean of 943,5 ms is of the same order as v3 E2 V3 controlled WiFi, 921,8 ms
  (2026-12-01, `docs/report_v3.md` E2-1). The difference between these days was not tested statistically.
- The 10 sessions on one channel ran without refusals, because bug #46 was fixed before the live block (section 8.3).

### P2 – channel mode: 50 held ticks, then one `close()`

**Table P2-1** (seed 2026120202, one channel per profile)

| Profile | Held | Refused | close gas | Gas per tick | Signing per tick, ms | Round trip Pi ↔ gateway per tick, ms | close L1 fee, wei |
|---|---|---|---|---|---|---|---|
| ev | 50 | 0 | 127 563 | 2 551,3 | 13,71 | 52,1 | 4,45·10¹² |
| toll | 50 | 0 | 127 551 | 2 551,0 | 13,80 | 48,0 | 3,78·10¹² |
| agent | 50 | 0 | 127 551 | 2 551,0 | 13,55 | 47,0 | 3,69·10¹² |
| sensor | 50 | 0 | 127 539 | 2 550,8 | 13,10 | 29,2 | 3,01·10¹² |

Source: `experiments/analysis/v3_1_p2.csv`, `experiments/results/v31_P2_20261202T055928Z.csv`.

**Hypothesis P2 (close gas equal to ev ± ~1 %): confirmed.** The largest difference is 24 gas, i.e.
0,02 %. The P4 simulated `close_only` was 127 515–127 517 (Table P4-1).

### P3 – live violations: which layer refuses first

All P3 trials were run as follows:
- **Channels.** 15 cases × 3 repetitions = 45 trials, each on a new channel, on the hold path.
  Random order (seed 2026120203).
- **Result.** **All 45 refused, 0 honest vouchers refused, `paid = 0` on all 45 channels
  on chain.**
- **Time reference.** t is measured from the start of the violation phase. For excessive-quantity cases this is
  the first inflated voucher: all of them were refused exactly at it (0,013–0,014 s = the network round trip).
- **The “attestor agrees” cases (`*_agree`, `agent.budget`)** were run with an attestor whose meter
  actually measures the service at the same inflated rate (rate switch). This models
  collusion, or a real service above the plausibility limit, so only the gateway layer remains.
  - **These attestors ran on the gateway PC, not the Pi:** `experiments/rate_attestors.py`, toll :8111, agent
    :8131, plain HTTP over 127.0.0.1. Each had a **one-time key**, deleted after
    P3; in the rows `merchant_location = pc_rate_attestor`.
  - The Pi services have no switch, and the deployment script does not allow one. The time at which the gateway
    layer fires is measured in seconds. The missing mTLS round trip to the Pi (tens of ms) does not change it.

**Table P3-1. Summary by case (first refusing layer in each trial)**

| Case | How | Attestor | Expected | First refusing layer (3 trials) | t, s (3 trials) | Gateway, s |
|---|---|---|---|---|---|---|
| `toll.rate_fresh` | 160 km/h from the first segment | Pi operator (honest) | attestor | attestor ×2, **gateway ×1** | 9,18; 9,07; 8,83 | 13,73; 9,07; 11,04 |
| `toll.rate_fresh_agree` | 160 km/h, the operator agrees | PC | gateway `implausible_rate` | gateway ×3 | 13,53; 9,10; 13,40 | (the same) |
| `toll.rate_full` | 1 segment, ≥ 40 s pause, then 160 km/h | Pi | attestor | attestor ×3 | 8,90; 8,86; 8,96 | 31,04; 30,96; 31,26 |
| `toll.rate_full_agree` | the same, the operator agrees | PC | gateway `implausible_rate` | gateway ×3 | 127,31; 113,43; 124,72 | (the same) |
| `toll.over8` | ~60 segments honestly, then +8 % | Pi | attestor `meter_mismatch` | attestor ×3 | 0,013–0,014 | – |
| `toll.over30` | ~10 segments, then +30 % | Pi | attestor | attestor ×3 | 0,013–0,014 | – |
| `agent.rate` | 2 requests/s | Pi edge server | attestor | attestor ×3 | 1,514 ×3 | 2,514 ×3 |
| `agent.rate_agree` | 4 requests/s, the server agrees | PC | gateway `implausible_rate` | gateway ×3 | 2,514 ×3 | (the same) |
| `agent.over8` | ~25 requests, then +8 % | Pi | attestor | attestor ×3 | 0,014 ×3 | – |
| `agent.over30` | ~10 requests, then +30 % | Pi | attestor | attestor ×3 | 0,013–0,014 | – |
| `agent.budget` | 0,9 requests/s (< the 1/s limit), the server agrees (1,8 × nominal) | PC | gateway `budget_exceeded` | gateway ×3 (41st request) | 45,57 ×3 | (the same) |
| `sensor.rate` | the sensor offers a reading every 0,5 s (`fast`) | Pi `sensorfault` | gateway `implausible_rate` | gateway ×3 | 0,74; 0,72; 0,70 | (the same) |
| `sensor.over8` | after 25 readings it counts +8 % | Pi `sensorfault` | buyer `count_mismatch` | device ×3 | 48,21–48,24 | – |
| `sensor.over30` | after 10 readings +30 % | Pi `sensorfault` | buyer `count_mismatch` | device ×3 | 18,21–18,25 | – |
| `sensor.badsig` | reading signed with another key | Pi `sensorfault` | buyer `bad_sensor_signature` | device ×3 | 0,004 ×3 | – |

Sources: `experiments/analysis/v3_1_p3.csv`, `experiments/results/v31_P3_20261202T061011Z.csv`.
The refusal reason for each voucher is in `v31_P3_vouchers_20261202T061011Z.jsonl`, and the table of all 45 trials
is in Appendix A. The column “Gateway, s” shows when, in the same trial, the gateway itself reached
`implausible_rate`: the trial continues after the attestor's refusal until the planned code fires.

**Hypothesis P3: confirmed with a refinement.**
- **What is confirmed:**
  - An excessive quantity beyond the tolerance is stopped by the attestor (toll, agent; 12/12).
  - Sensor excess and a bad signature are stopped by the buyer (9/9).
  - The budget is stopped by the gateway (3/3).
  - The sensor rate is stopped by the gateway (3/3).
  - No transaction was sent (45/45 `paid = 0`).
- **Refinement: excessive rate when the attestor is honest.** With an honest meter, the toll and agent
  rate is usually stopped first by the **attestor**: its meter sees that the device declares
  more than was delivered. The gateway fires later in the same trial. When the attestor agrees,
  the rate is stopped by the gateway (9/9). So the gateway limit also works on its own, but it is the second line
  of defence, not the first.
- **One deviation.** In the 1st repetition of `toll.rate_fresh` (CSV `rep = 0`) the gateway came first, not
  the attestor (`docs/ai_errors.md` #47). The reason – below.

**Why the toll fresh-channel times split between 9,1 s and 13,5 s (#47).**
- The gateway counts elapsed time as min(device Δt, gateway Δt). The device's voucher timestamp is in
  whole seconds, so the device Δt can be up to 1 s shorter than the real one. At 0,361 segments/s,
  that is 0,36 segment of allowance.
- In 2 of the 6 fresh-channel trials the gateway saw “6,000 s since the first” at the 4th voucher, although really
  6,8 s had passed, and refused already there (9,07 s and 9,10 s). In the other cases it refused at the 6th voucher (13,4–13,5 s).
- In the 1st repetition of `toll.rate_fresh` this coincided with the voucher at which the honest operator also refuses.
  The gateway policy runs before the merchant is called, so the gateway was recorded first.
- The rounding only makes the gateway stricter for a device that declares too fast. Honest toll traffic
  (0,25 segments/s) was not refused once in the P1 block.
- My forecast and the choice of sizes did not account for this rounding (#47). In the anvil rehearsal the other side of
  the rounding happened to come up.

**Why after a pause the gateway refuses after ≈ 31 s and not after 121,5 s (the author's question).** Measured
`toll.rate_full`: 30,96–31,26 s; the forecast from a replay of the real policy code – 31,5 s.
- **The gateway state “freezes” at the last countersigned voucher.** A voucher that the attestor refuses
  is not recorded by the gateway (two-phase acceptance, #12). So after the attestor's first refusal the gateway's channel
  state stays at the last countersigned voucher (≈ 6,75 s).
- **From then on each voucher is judged as the whole quantity declared since then.** The quantity grows at the full
  0,444 segments/s, and is compared against the frozen tokens plus a refill capped at 10,83 segments.
  The refusal comes ≈ 10,83 / 0,444 = 24,4 s later.
- **At unit level everything is different.** There every voucher is recorded, and a full bucket is drained only by
  the excess above the limit (0,083 segments/s), so the refusal comes after 121,5 s.
- **The real policy code reproduces both numbers:** 121,5 s and 31,5 s, and on a fresh channel in both modes
  13,5 s (`experiments/p3_bucket_replay.py`, `experiments/test_p3_bucket_replay.py`,
  `experiments/analysis/v3_1_p3_bucket_replay.json`).
- **When the attestor agrees (`toll.rate_full_agree`),** this effect does not occur. Measured live 113,4;
  124,7; 127,3 s (mean 121,8 s), forecast – 121,5 s. The spread comes from the same whole-second
  timestamp and the real voucher rhythm; the anvil rehearsal gave 132,6 s.
- The effect only makes the gateway stricter after an attestor refusal; it does not touch honest traffic.

### P4 – mainnet cost simulation with the v3 contract (instead of the Δ method)

The `eth_simulateV1` simulation ran at the 2026-10-14 reference blocks: Ethereum 26 192 178, Base
52 604 441. The same 2026-10-14 prices were used (`experiments/p4_costs.py`). Read-only, no keys.

**Node change.**
- Ethereum: publicnode no longer serves the 2026-10-14 state (“Archive requests require a personal token”),
  so eth.drpc.org (no key) was used.
- Base: as on 2026-10-14, mainnet.base.org.
- **Check:** the recomputed 7 201-block fee history matches the stored one (median
  116 328 938 wei).
- **Validation rule** (the v2 baseline re-simulated at the same block; `docs/decisions.md`)
  held.
- **Control:** the v3 testnet simulation differs from the E1 real transactions by −38…+5 gas (`settle`: −6).
- Sources: `experiments/analysis/v3_1_p4.json`, `v3_1_p4_validation.csv`.

**Table P4-1. v3 gas and cost (2026-10-14 prices, 2 228,86 EUR/ETH; median [p10–p90])**

| Operation | Gas Ethereum / Base | Ethereum L1, EUR | Base L2, EUR |
|---|---|---|---|
| settle, per payment | 77 891 / 77 895,8 | 0,0202 [0,0116–0,1426] | 0,00105 [0,00105–0,00116] |
| settle, first in the channel | 112 097 / 112 097 | 0,0291 | 0,00151 |
| open (later channel) | 178 821,2 / 178 827,2 | 0,0464 | 0,00240 |
| close (the only settlement) | 127 517,4 / 127 515 | 0,0331 | 0,00171 |
| close (after settlements) | 93 317,4 / 93 315 | 0,0242 | 0,00125 |
| deploy (one-time) | 2 290 527 | 0,594 | 0,0307 |
| per tick, channel, close/200 | 637,6 | 0,000165 | 0,0000086 |
| per tick, channel, (open+close)/200 | 1 531,7 | 0,000397 | 0,0000205 |

Sources: `experiments/analysis/v3_1_p4_table27.csv`, `v3_1_p4_costs.csv`, `v3_1_p4_gas.csv` (5
repetitions per operation). The Base L1 data fee was measured with v3 transactions (settle –
a 760 B signed transaction); the earlier v3 Δ method had kept the v2 fee.

**Hypothesis P4 (simulated v3 settle within ±100 gas of the Δ method's 77 848 / 77 836): confirmed.** Difference
Ethereum +43, Base +59,8.

**Table P4-2. 3-of-3 v3 compared with a single-signature baseline with `payout` (simulated on the same day, at the same
block)**

| Row | Single signature with `payout` | 3-of-3 v3 | Difference |
|---|---|---|---|
| settle gas, Ethereum / Base | 61 651,6 / 61 648 | 77 891 / 77 895,8 | +16 239 (+26,3 %) / +16 248 (+26,4 %) |
| settle, first in the channel | 95 851,6 / 95 846,8 | 112 097 / 112 097 | +16 245 / +16 250 |
| settle, EUR Ethereum (median) | 0,015985 | 0,020196 | +26,3 % |
| settle, EUR Base (median) | 0,000829 | 0,001048 | +26,4 % |
| Base L1 data fee settle (median) | 1,95·10⁹ wei (440 B tx) | 2,86·10⁹ wei (760 B tx) | +47 % |
| settle per block (60 M gas Ethereum / 400 M Base) | 973 / 6 488 | 770 / 5 135 | −20,9 % |
| deploy | 2 148 453 | 2 290 527 | +142 074 |

Sources: `experiments/analysis/v3_1_p4_gas.csv`, `v3_1_p4_costs.csv`, `v3_1_p4.json`. The single-signature
baseline is the test contract `contracts/test/baseline/SingleSigPayoutChannel.sol`, which pays to `payout`
as v3 does.

**Correction.** `docs/report_v3.md` estimated the 3-of-3 cost premium as ≈ +14 255 gas
(≈ +22,4 %). Measured: **+16 239 (+26,3 %)**, so Table P4-2 should be used instead of the estimate (#49).

**Why is the premium larger with `payout` (+26,3 %) than without it (v2: +22,7 %)?**

The author noticed the contradiction. If the same `payout` cost is added to both contracts, the ratio should
fall, not rise. Checked in three ways with the `experiments/p4_baseline_compare.py` script:
- both contract pairs compared line by line;
- all five contracts compiled in a temporary Foundry project;
- the same simulation run at the same P4 block, and on a local anvil one
  later `settle` traced step by step.

All checked bytecodes match the repository and `results-v2` builds. The compiler is the same everywhere:
solc 0.8.36, **optimizer off**.

**Line-by-line contract comparison.**
- **The v3 pair compares directly.** `SingleSigPayoutChannel` is exactly the v3 `PaymentChannel` without the two
  signatures. Removing only the `sigGateway`/`sigMerchant` parameters and the two `recoverCalldata`
  lines from the v3 code gives byte-for-byte the same code. Storage layout, events, `close()`, the shared
  `_applyVoucher` function and the checks are identical.
- **The v2 pair was not fully like for like.** `SingleSigChannel` has no `close()` and `ChannelClosed`, and
  its `settle` checks are written inline, without `_applyVoucher`. A like-for-like v2 baseline (the v2
  `PaymentChannel` without the two signatures) is only 55 gas more expensive, so the v2 figure barely changes.

**Table P4-3. Gas of a later `settle`, the same simulation (Ethereum block 26 192 178; Base gives the same
picture)**

| Pair | 3-of-3 | Single signature | Premium |
|---|---|---|---|
| v2, as `throughput_onchain.csv` (baseline without `close`/`_applyVoucher`) | 77 229,8 | 62 929,0 | +14 301 (+22,7 %) |
| v2, like-for-like baseline | 77 229,8 | 62 984,4 | **+14 245 (+22,6 %)** |
| v3, like-for-like baseline (P4) | 77 896,2 | 61 649,2 | **+16 247 (+26,4 %)** |

Sources: `experiments/analysis/v3_1_p4_baseline_compare.json`, `v3_1_p4_baseline_compare_gas.csv`.

**The real cause – a storage read (SLOAD).**
- **Where the receiver lives.** In the v3 `Channel` struct `payout` is kept in slot 7 together with `closed`
  (offset 1). The `closed` checks have already read it, so `payout` comes from a “warm” read (100
  gas). The v2 receiver was `merchant`, which has its own slot 2.
- **v2 baseline.** The single-signature baseline had to read the `merchant` slot “cold” (2 100 gas) just to
  pay. The 3-of-3 contract reads that slot during the merchant signature check, so it is already warm for the transfer.
  So the 3-of-3 adds only one extra cold read (`gateway`).
- **v3 baseline.** The receiver costs the baseline almost nothing, while the 3-of-3 still has to read both
  `gateway` and `merchant` cold. So the premium grows by one cold read, ≈ 2 000 gas.

A step-by-step trace confirms that the number of cold SLOADs matches this explanation:

| Contract | Cold SLOAD | Warm SLOAD |
|---|---|---|
| v2 3-of-3 | 7 | 3 |
| v2 baseline (both) | 6 | 2 |
| v3 3-of-3 | 7 | 4 |
| v3 baseline with `payout` | **5** | 4 |

The v3 `Settled` event has one more address: in both v3 contracts that is +256 LOG gas. So `payout`
is not the same cost for both contracts: for the baseline it is cheaper than the v2 receiver (−1 335 gas), and for the 3-of-3 contract
more expensive (+666).

**Like-for-like figures:**
- v2: **+22,6 %** (+14 245 gas);
- v3: **+26,4 % / +26,3 %** (Ethereum / Base, +16 247 / +16 244).

Both hold only for this build, with the optimizer off. With the optimizer the absolute gas
would be different; this was not measured.

### P5 – gateway work, single core, N = 1000, the same run

| Path | ms per voucher | Vouchers/s |
|---|---|---|
| single signature | 6,546 | 152,8 |
| v2 3-of-3 | 17,546 | 57,0 |
| v3 baseline (the v2 path in the same code) | 17,666 | 56,6 |
| **v3 gateway** (+ policy 0,124 ms, receipt signing 4,844 ms) | **22,633** | **44,2** |

Sources: `experiments/analysis/v3_1_p5.json`, `v3_1_p5_gateway.csv` (2026-12-02 00:27–00:28 UTC,
commit `c40` plus uncommitted changes, pure-Python ECDSA).

The single-signature and v3 paths were measured **on the same day and in the same run**. The v3 gateway is
**3,46×** slower than the single-signature path, and the v2 3-of-3 – 2,68×. This removes the “different days”
caveat (v2: 7,07 ms on 2026-10-15, v3: 22,66 ms on 2026-12-01).

### P6 – sequential live throughput, v3

Profile `ev_charging_scaled`, sequential gateway, 30 payments without pauses (seed 2026120206):

| Measure | Value |
|---|---|
| Settled | 30/30 |
| Latency | 929,6 ± 32,3 ms (SD 86,5, median 960,9) |
| Duration and rate | 33,2 s, **0,90 payments/s** |
| Blocks | 30 distinct blocks, 1 settlement each (max. 1) |

Sources: `experiments/analysis/v3_1_p6.csv`, `experiments/results/v31_P6_20261202T055711Z.csv`.

**Hypothesis P6 (“the v2 limit also holds for v3”): not confirmed in this form, because between v2 and v3 the
network changed (Denim, see below; #48).**
- **What it was in v2.** The limit was one settlement per Base block: 0,50 payments/s, with a block every 2,0 s
  (`docs/measurements.md`, v2 “Live pipeline”; `cc_base-sepolia_k1_20261015T195753Z-6a2f7a.csv`).
- **What it is now.** Block period **0,20 s**: the settlements landed in blocks 66 345 858–66 346 019,
  i.e. 161 blocks in 32,2 s.
- **What this means.** The rule “one settlement per block” still holds for a sequential gateway (max. 1
  per block), but the rate is now limited by the round trip of one payment (≈ 1,07 s), not by the block period. The v2 and v3
  throughput figures were measured on a different network, so their ratio is not an effect of the v3 code.
- **Correction.** The `docs/report_v3.md` forecast (“the limit is the same – one settlement per Base block”)
  relied on the outdated 2 s period.

### Base Sepolia “Denim” upgrade: which data are before, which after

**What changed.** Base Sepolia **Denim** was activated on **2026-10-21 18:00 UTC** (Base Mainnet –
2026-11-05 18:00 UTC). Source: https://docs.base.org/upgrades/denim/200ms-blocks, read
2026-12-02. According to this source:
- instead of one canonical block every 2 s, five canonical blocks per second are produced (every 200 ms);
- each block has its own number, receipts and an unsafe → safe → finalized cycle;
- Flashblocks are no longer produced;
- the block header `timestamp` stays in whole seconds, so five blocks share the same second.

The page does not describe how the `pending` tag is interpreted after Denim; this report does not need it, because `t4`
and `t5` do not use it (`gateway/relayer.py`).

**Datasets:**
- **before Denim** – results-v1 and results-v2 (2026-10-14…16): the M5, RPC, finality and concurrency sessions;
- **after Denim** – all results-v3 (2026-12-01) and v3.1 (2026-12-02) live measurements.

**What `t4` means – checked in the code and the receipts, not assumed.**
- **How `t4` and `t5` are marked** (`gateway/relayer.py`). `t4` is written when
  `wait_for_transaction_receipt` returns the receipt. The gateway then asks `eth_blockNumber`; the first answer
  is recorded as `headAtReceipt` (no clock needed). `t5` is written when the node head reaches the receipt's
  block (1 confirmation).
- **The table shows** whether the receipt arrived before its block became the node head (pre-confirmation),
  or only then (canonical block).

**Table D-1. Meaning of `t4` before and after Denim**

| Dataset | Date | Block period | Head ≥ receipt block at `t4` | `t4` earlier than the block time | `t5 − t4`, median |
|---|---|---|---|---|---|
| v2 `cc_base-sepolia_k1…k8` (5 files) | 2026-10-15/16 | 2,0 s | **0 %** | 100 % (median −0,83…−1,87 s) | 1 094–1 310 ms |
| v3 E2 (3 files) | 2026-12-01 | 0,20 s | **100 %** | 15–31 % | 68–70 ms |
| v3.1 P1, P6 | 2026-12-02 | 0,20 s | **100 %** | 2,5 % / 3,3 % | 72 / 75 ms |

Sources: `experiments/analysis/v3_1_denim_t4_check.csv` (`experiments/denim_t4_check.py`, reads files
only). After Denim the cases of “`t4` earlier than the block time” are an artefact: the block time is in whole
seconds, plus the PC clock offset. The deciding column is “head ≥ receipt block”, which needs no
clock.

**Conclusions.**
- **`t4` before Denim** was the Flashblocks pre-confirmation: the receipt arrived before the 2 s
  block became the node head. The sealed block was marked by `t5`, 1,1–1,3 s later
  (`docs/measurements.md`, 2026-10-15 correction).
- **`t4` after Denim** is the receipt of a block that is already the canonical node head (a 200 ms block; still “unsafe”,
  not safe and not finalized). `t5` comes almost immediately (≈ 70 ms).
- **Comparability.** The v3 and v3.1 `latency_ms` (≈ 0,92–0,95 s) **is not equivalent** to the v1/v2 “≈ 1 s to
  pre-confirmation” – these are different events. It is closer to the v1/v2 “to the sealed block”
  measure (≈ 2,3–2,4 s), but that too is a different block model, so we do not compare them directly. The component
  “chain (`t4 − t3`)” (≈ 0,2 s) is of similar size before and after Denim, but means different things.
  v3 and v3.1 are comparable with each other (and so is E2 V0 → V3 on the same day).
- **Finality after Denim was not measured.** The results-v2 values (Base safe ≈ 1,3–2 min, finalized
  ≈ 17,5 min after `t4`; `docs/measurements.md`, “Session v2-1”) were measured before Denim and from a different `t4`. They
  cannot be applied to the v3 and v3.1 data.

### Additionally – check of #40 (held vouchers above the deposit)

Checked 305 `results-v3` vouchers and trials: **0 exceeded the channel deposit** (largest ratio to the
deposit 0,45). Source: `experiments/analysis/v3_1_ai40_check.json`.

---

## 4. Updated values: the cost table and the gateway-work table

- **Cost table (mainnet, 2026-10-14 prices).**
  - Instead of the Δ method (`v3_table27.csv`) use Table P4-1 (`experiments/analysis/v3_1_p4_table27.csv`).
    Main figures: settle 77 891 / 77 895,8 gas, €0,0202 / €0,00105; per tick in a channel (open+close)/200
    – €0,000397 / €0,0000205.
  - The economic conclusion (smallest tick value at which the fee is ≤ 1 %) does not change: ≈ 0,105 EUR when
    every tick is settled on Base, and ≈ 0,0021 EUR when a 200-tick channel is used.
- **Gateway-work / comparison table.**
  - Record P5: single signature 6,546 ms (152,8/s), v2 3-of-3 17,546 ms (57,0/s), v3 22,633 ms (44,2/s),
    all on the same day.
  - From P4-2 record the gas premium: +16 239 (+26,3 %), simulated with the `payout` baseline, not an estimate. Next to it
    add the like-for-like v2 figure +22,6 % and the explanation of why they differ (P4-3: the receiver's slot).
  - Live throughput: 0,90 payments/s (P6) and the explanation that the block period is now 0,20 s.

---

## 5. Security-table rows for the new profiles

| # | Case | Test / trial | Where refused | Code / result | Live? |
|---|---|---|---|---|---|
| i | toll: excessive rate, operator honest | `toll.rate_fresh`, `toll.rate_full` | operator (attestor), then the gateway | `meter_mismatch`, later `implausible_rate` | **yes** 6/6 (1/6 gateway first, #47) |
| j | toll: excessive rate, operator agrees | `toll.rate_*_agree` | gateway | `implausible_rate` (fresh channel 9,1–13,5 s, full bucket 113–127 s) | **yes** 6/6, attestor on the PC |
| k | toll: excess vs the operator (+8 %, +30 %) | `toll.over8`, `toll.over30`; G1 unit tests | operator | `meter_mismatch` | **yes** 6/6 |
| l | agent: excessive request rate | `agent.rate` / `agent.rate_agree` | edge server / gateway | `meter_mismatch` / `implausible_rate` | **yes** 3/3 + 3/3 |
| m | agent: excess vs the edge server | `agent.over8`, `agent.over30` | edge server | `meter_mismatch` | **yes** 6/6 |
| h (v3 row updated) | agent: budget exceeded | `agent.budget`; `test_budget_exceeded` | gateway | `budget_exceeded` at the 41st request (45,57 s) | **yes** 3/3 (v3 – locally only) |
| n | sensor: readings too frequent | `sensor.rate` (D2 `fast`) | gateway | `implausible_rate` (≈ 0,7 s) | **yes** 3/3 |
| o | sensor: counts more readings than it delivered | `sensor.over8`, `sensor.over30` | buyer (device) | `count_mismatch`, no tx sent | **yes** 6/6 |
| p | sensor: reading signed with a key that is not the pinned one | `sensor.badsig` | buyer | `bad_sensor_signature` | **yes** 3/3 |
| q | Excess within the tolerance (toll ≤ 4,4 % + 1 segment, agent + 1 request) | G1/G3 unit tests | **nowhere** | accepted – residual risk, bounded at channel level (as v3 e′) | no (P3 had no such sizes) |
| r | Session “farming”: +1 unit in each new session | `test_one_extra_unit_per_session_is_still_refused` | attestor | `meter_mismatch` | locally |

Sources: `experiments/analysis/v3_1_p3.csv`, `merchant/test_multisession_counter.py`,
`docs/decisions.md`. All tests pass in this working copy: pytest 409 (1 skipped), `forge test`
75/75.

---

## 7. Open questions and what did not work

- **Excesses within the tolerance** (toll ≤ 4,4 % + 1 segment, agent + 1 request) were not tested
  live. They are accepted by design. P3 tested only sizes above the tolerance.
- **The “attestor agrees” variant** was modelled with a separate PC attestor with a rate switch, not with real
  collusion and not with the Pi service. It shows the gateway layer on its own, but not how collusion would look
  in a real system.
- **Whole-second device timestamps.** They make the gateway slightly stricter than designed
  (up to 0,36 segment of allowance in the toll profile). This had no effect on honest traffic (P1 0/120), but
  for borderline profiles (high rate right at the limit) the timestamps may need to be more precise. This cannot
  be done by changing `Voucher`: the field is in the service fields and in `serviceRef`.
- **Finality after Denim was not measured.** The v3 and v3.1 `t4` is a canonical 200 ms block (unsafe), not safe and not
  finalized. The results-v2 finality values hold only for pre-Denim data (Table D-1).
- **Sensor violations** were tested only with one special instance (`sensorfault`, D2).
  The honest sensor has no fault switch, so the same process in both cases was not tested.
- **Merchants on the same Pi** (other Linux users). The other-device variant (v3 E7) is still
  not measured.
- **#46 was fixed before the live block**, but only for the toll and agent meters. The ev_charging behaviour did not change.
  The results for honest multi-session channels rest on P1 (10 sessions per channel, 0 refusals) and the unit tests.
- **The L1 data fee** was low on this day (in the pre-flight check 0,79–1,48·10¹² wei per settle).
  Testnet fees are not converted to EUR.
- **Code state.** The results are tied to `c41` plus uncommitted files (code hash
  `c9a707b97a417d19`). The `results-v3.1` tag will be meaningful only after the author's commit.

---

## 8. What happened on the experiment day (briefly)

### 8.1. Course of the day
P4 and P5 were done without the Pi; then the #40 check was done. After that came the G4 tooling and the anvil dress
rehearsal. Live, everything ran sequentially: P1 → P6 → closes → P2 → P3 → on-chain check. All times and
files – `docs/measurements.md`, “v3.1 G4 experiment day”.

### 8.2. The author's additions
After the first rehearsal the author added to P3:
- the “attestor agrees” variants;
- a budget trial, rearranged so that only the budget could fire (#45);
- the requirement to record the first refusing layer for each P3 trial;
- the question about the 31 s vs 121,5 s difference (section 3).

### 8.3. #46 – an attestor bug found in the dress rehearsal
- **What was wrong.** In the meter profiles (toll, agent) the attestor summed each session's
  **rounded** reading. As a result an honest 10-session channel (the P1 shape) was refused after only 2 sessions.
- **Fix.**
  - The exact readings are now summed and only the channel total is rounded.
  - The excess is bounded exactly as before.
  - The shortfall can additionally be smaller by less than one unit per finished session: this is the
    unfinished unit that per-unit payment never pays for.
- **Tests.** `merchant/test_multisession_counter.py` – 10 sessions of toll and agent, 6 seed pairs; session
  “farming” (row r) is still refused.
- **Deployment.** The Pi services were updated by the author's re-run of `deploy/setup_v3_1_merchants.sh`.

### 8.4. Other errors of the session
Other errors of this session: #42–#45, #47–#49 (`docs/ai_errors.md`).

---

## Appendix A. All 45 P3 trials (first refusing layer in each)

The trial order is the execution order. “Attestor” states where the merchant role ran:
- Pi – the honest Pi services;
- in the sensor cases – `iotpay-merchant@sensorfault` `0x5AB6…5092:8121`;
- PC – the “attestor agrees” instances with one-time keys.

“Planned code reached” – when, in the same trial, the code planned for the case fired.

| # | Case | Rep. | Channel | Attestor | First refusing layer | Code | t, s | Planned code reached, s | As expected |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `sensor.rate` | 1 | `0x2377…3223` | Pi | gateway | `implausible_rate` | 0,738 | 0,738 | yes |
| 2 | `sensor.over30` | 2 | `0x96B5…9E1C` | Pi | device (buyer) | `count_mismatch` | 18,214 | 18,214 | yes |
| 3 | `toll.over8` | 2 | `0xbe8C…26a2` | Pi | attestor | `meter_mismatch` | 0,013 | 0,013 | yes |
| 4 | `sensor.over8` | 2 | `0xCDc3…153d` | Pi | device (buyer) | `count_mismatch` | 48,221 | 48,221 | yes |
| 5 | `agent.budget` | 2 | `0x93f2…760C` | PC (`pc_rate_attestor`) | gateway | `budget_exceeded` | 45,569 | 45,569 | yes |
| 6 | `toll.rate_fresh_agree` | 3 | `0xB627…a282` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 13,526 | 13,526 | yes |
| 7 | `agent.rate_agree` | 2 | `0xB7b5…8289` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 2,514 | 2,514 | yes |
| 8 | `sensor.over8` | 1 | `0xE2cA…F78a` | Pi | device (buyer) | `count_mismatch` | 48,237 | 48,237 | yes |
| 9 | `toll.rate_fresh` | 3 | `0x045A…0dED` | Pi | attestor | `meter_mismatch` | 9,184 | 13,731 | yes |
| 10 | `toll.rate_fresh_agree` | 1 | `0xFBD5…4E96` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 9,096 | 9,096 | yes |
| 11 | `toll.over8` | 1 | `0xc192…7264` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 12 | `agent.rate_agree` | 1 | `0xD931…E9f5` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 2,514 | 2,514 | yes |
| 13 | `sensor.badsig` | 3 | `0x9BFa…A9Ed` | Pi | device (buyer) | `bad_sensor_signature` | 0,004 | 0,004 | yes |
| 14 | `toll.rate_fresh_agree` | 2 | `0x00a0…59b8` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 13,396 | 13,396 | yes |
| 15 | `toll.rate_full_agree` | 2 | `0x0FE6…D4E8` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 127,310 | 127,310 | yes |
| 16 | `agent.over30` | 3 | `0xb274…ac4b` | Pi | attestor | `meter_mismatch` | 0,013 | 0,013 | yes |
| 17 | `agent.over8` | 1 | `0xFb5D…Fa73` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 18 | `agent.rate_agree` | 3 | `0x4746…2ecf` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 2,514 | 2,514 | yes |
| 19 | `toll.over30` | 2 | `0x37D7…6900` | Pi | attestor | `meter_mismatch` | 0,013 | 0,013 | yes |
| 20 | `toll.rate_fresh` | 1 | `0xd99a…1091` | Pi | gateway | `implausible_rate` | 9,069 | 9,069 | **no** (#47) |
| 21 | `agent.over30` | 1 | `0x0a59…58B1` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 22 | `agent.budget` | 1 | `0xAECb…eDe9` | PC (`pc_rate_attestor`) | gateway | `budget_exceeded` | 45,569 | 45,569 | yes |
| 23 | `toll.over30` | 3 | `0xBc56…063d` | Pi | attestor | `meter_mismatch` | 0,013 | 0,013 | yes |
| 24 | `sensor.rate` | 2 | `0xf923…7758` | Pi | gateway | `implausible_rate` | 0,721 | 0,721 | yes |
| 25 | `agent.budget` | 3 | `0x26a6…2f87` | PC (`pc_rate_attestor`) | gateway | `budget_exceeded` | 45,570 | 45,570 | yes |
| 26 | `sensor.badsig` | 1 | `0x1DCe…5cFd` | Pi | device (buyer) | `bad_sensor_signature` | 0,004 | 0,004 | yes |
| 27 | `toll.rate_full` | 1 | `0x5362…a462` | Pi | attestor | `meter_mismatch` | 8,900 | 31,041 | yes |
| 28 | `agent.over30` | 2 | `0x5424…ab70` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 29 | `agent.over8` | 2 | `0x6918…8b0b` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 30 | `agent.rate` | 2 | `0xf5aF…696c` | Pi | attestor | `meter_mismatch` | 1,514 | 2,514 | yes |
| 31 | `toll.rate_full` | 3 | `0x9cea…88eA` | Pi | attestor | `meter_mismatch` | 8,861 | 30,958 | yes |
| 32 | `sensor.over30` | 3 | `0x731c…1A22` | Pi | device (buyer) | `count_mismatch` | 18,230 | 18,230 | yes |
| 33 | `toll.over8` | 3 | `0x0CFd…4100` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 34 | `sensor.over30` | 1 | `0x2507…e749` | Pi | device (buyer) | `count_mismatch` | 18,247 | 18,247 | yes |
| 35 | `sensor.rate` | 3 | `0x80C1…d8b0` | Pi | gateway | `implausible_rate` | 0,703 | 0,703 | yes |
| 36 | `toll.rate_full_agree` | 1 | `0x9590…25dE` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 113,434 | 113,434 | yes |
| 37 | `toll.rate_full_agree` | 3 | `0xb3f0…a401` | PC (`pc_rate_attestor`) | gateway | `implausible_rate` | 124,717 | 124,717 | yes |
| 38 | `agent.rate` | 3 | `0xAaaA…03Fc` | Pi | attestor | `meter_mismatch` | 1,514 | 2,514 | yes |
| 39 | `toll.over30` | 1 | `0x2ee9…9160` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 40 | `toll.rate_full` | 2 | `0x5F5f…c3b5` | Pi | attestor | `meter_mismatch` | 8,965 | 31,261 | yes |
| 41 | `agent.over8` | 3 | `0xaa09…73c1` | Pi | attestor | `meter_mismatch` | 0,014 | 0,014 | yes |
| 42 | `agent.rate` | 1 | `0x6064…dbdA` | Pi | attestor | `meter_mismatch` | 1,514 | 2,514 | yes |
| 43 | `sensor.badsig` | 2 | `0x595B…49E5` | Pi | device (buyer) | `bad_sensor_signature` | 0,004 | 0,004 | yes |
| 44 | `sensor.over8` | 3 | `0x8941…311a` | Pi | device (buyer) | `count_mismatch` | 48,206 | 48,206 | yes |
| 45 | `toll.rate_fresh` | 2 | `0x5332…D23C` | Pi | attestor | `meter_mismatch` | 8,834 | 11,043 | yes |

Source: `experiments/results/v31_P3_20261202T061011Z.csv` (the table was generated from it, without manual copying).
