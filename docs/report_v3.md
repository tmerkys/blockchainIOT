# Prototype v3 report: security changes, experiments and results

Prepared 2026-12-01 for the v3 experiments E1–E7 (decisions in `docs/decisions.md`). Branch `v3-security`; measurement day
2026-12-01, Base Sepolia, a single RPC node (publicnode). All numbers are taken from repository files;
each table names its source. Numbers are written with a decimal comma.

**The “±” notation.** In every table of this report and in all earlier summaries
(`docs/measurements.md`), “mean ± h” means the **half-width of the 95 % confidence
interval** from Student's t distribution: h = t(0,975; n−1) · SD / √n. It is **not** the standard
deviation; SD is given in a separate column. Checked: V0 (controlled WiFi) 932,3 ± 38,9 ms
corresponds to SD = 104,2 ms, n = 30 (`experiments/analysis/v3_e2_latency.csv`).

---

## 1. What changed and why

**F1 – a separate payout address `payout`** (`c21`, `c22`). In v2 the funds went to the address of the
countersigning key (merchant), so a stolen key also meant stolen funds. A v3 channel has an
immutable field `payout`; `settle()` and `close()` pay only to it. So that the funder cannot write in
its own address, `open()` checks the merchant's EIP-712 consent `OpenTerms(device, gateway, merchant, payout,
deadline)`; the chain and the contract address enter through the EIP-712 domain. The consent has an expiry
(`deadline`), so that the merchant can withdraw an old, e.g. compromised, `payout`. There is no function
that would change `payout`.

**F2 – service profile and plausibility check at the gateway** (`c23`, `c24`). The v2 gateway checked only
signatures, and the kWh were visible only inside the `serviceRef` hash. In v3 the device also sends the plain service fields.
The gateway recomputes `serviceRef`, checks the amount (units × price) and the rate against the profile
(`config/service_profiles.json`). The rate is limited by a token bucket: at most 30 s of energy at maximum
power, refilled by min(device Δt, gateway Δt). A refusal = HTTP 422 with a reason
code; no transaction is sent.

**F3 – the merchant as a separate service with its own meter** (`c25`, `c26`). The merchant key was
removed from the device program and its `.env`. The merchant service (FastAPI) runs as a separate Linux
user `merchant`; the key is kept in `/etc/iotpay-merchant` (700). The service has an independent
meter model (±0,5 %) and countersigns only when the channel total matches its own measurement:
an error of 1,1 % plus a 0,25 s timing allowance is permitted. Flow: Pi → gateway → merchant → chain.
A further change: **channel** totals are compared, not session totals (error #15, see `docs/ai_errors.md`).

**F4 – TLS on every link** (`c27`). Own CA, TLS 1.3 only, CA pinned without the system store,
a long-lived (keep-alive) connection, no HTTP fallback. Gateway → merchant uses mutual TLS (mTLS).
The handshake is done before the first voucher, so it is not on the voucher path.

**F5 – signed gateway response** (`c28`). The gateway returns an EIP-712
`SettlementReceipt(channel, nonce, cumulativeAmount, txHash, chainId)` with its signature. The device
checks that the signer is the gateway address **pinned in its `.env`** and that the fields match the voucher it sent.
Independent verification through another RPC node – `scripts/verify_onchain.py`.

**F6 – new profiles (`toll`, `sensor_data`, `agent_compute`) – not implemented.** No time was left; in the spec's
section F priorities F6 is last. For the same reason there is no E6 (see section 9).

---

## 2. Keys and roles: v2 and v3

| Key | v2: where it is kept | v3: where it is kept | What it signs | What an attacker who steals the key can do (v3) |
|---|---|---|---|---|
| Device | Pi keystore (generated on the Pi) | the same | device agent: vouchers | Sign vouchers. Without the merchant's countersignature and the gateway's signature it cannot settle them; excessive quantities are refused (F2, F3), except for the residual tolerance (section 4). |
| Merchant | **Pi `~/iotpay/.env`, the same program as the device** | Pi, a separate service, user `merchant`, `/etc/iotpay-merchant` (700); the device user cannot read it | merchant service: countersigning, `OpenTerms` consent | Countersign and give consent. The funds still go only to `payout`. Consent to a new `payout` is valid only for channels the attacker funds itself (`test_stolenMerchantKeyOnlyOpensChannelsTheThiefFunds`). |
| Gateway | PC `.env` | PC `.env` (v3: NTFS ACL for the author's account only) | gateway: countersigning vouchers, voucher responses (F5), paying gas | Cannot move funds alone (3-of-3). Can forge a “settled” response; only `verify_onchain.py` detects this. |
| Funder | PC `.env` (in the lab the same key as the gateway) | the same | opening channels, receiver of refunds | Loses control of the uncommitted balance; cannot redirect an open channel's funds to another address (`payout` needs the merchant's consent). |
| `payout` wallet | – (did not exist in v2) | not in the system (cold wallet, `0x2474…61d5`) | nothing in the system | – |
| TLS keys | – | gateway server key on the PC; merchant server key on the Pi; gateway client certificate (mTLS) on the PC | TLS handshakes | Intercept that link (MITM). Cannot forge vouchers (EIP-712 signatures). |

Sources: `docs/decisions.md` (F1, F3, F4, F5), `docs/measurements.md` (smoke tests v3-S2 and v3-S3:
deployment check).

---

## 3. E1–E7 results

### E1 – gas cost of `payout`

| Call | v2 (real, Base Sepolia) | v3 (real, Base Sepolia) | Δ | Δ % | v3 Foundry |
|---|---|---|---|---|---|
| deploy | 2 037 870 | 2 290 527 | +252 657 | +12,4 % | – |
| open (first) | 167 067 | 195 968 | +28 901 | +17,3 % | 195 920 |
| open (later) | 149 967 | 178 868 | +28 901 | +19,3 % | 178 820 |
| **settle** | **77 290** | **77 909** | **+619** | **+0,80 %** | 77 945 |
| close_only | 143 590 | 127 515 | −16 075 | −11,2 % | 127 551 |

Sources: `experiments/results/e1_base-sepolia_20261130T173514Z-300acc.csv` (v3 tx);
`experiments/costs.py` `MEASURED_BY_VERSION["v2"]` (v2 tx); `contracts/snapshots/PaymentChannel.json`
(Foundry); summary in `docs/measurements.md`, “Session v3-E1”.

`settle` became 0,80 % more expensive, because `payout` shares a storage slot with `closed`. `open` costs more because of the consent
check and the new slot; `close` becomes cheaper. **Hypothesis “settle +~3 %” not confirmed:** the increase is
smaller, +0,80 %. Cost in euros – section 7.

### E2 – latency ablation (V0 → V3)

Conditions: V0 = v2 code (`results-v2`); V1 = + separate merchant; V2 = + TLS/mTLS; V3 = + signed
response (full v3); V3cc = V3, but the device uses `coincurve` (C library). All variants were run
interleaved, in random order, n = 30 each. Controlled WiFi: power saving off,
governor `performance`. Default WiFi: power saving on, governor also
`performance`. 210/210 settlements confirmed by an independent node. `latency_ms` = t0 (Pi) → t4
(receipt), measured on the Pi clock.

**Table E2-1. Overall latency, ms**

| WiFi | Variant | Metric | n | Mean | SD | ± (95 % CI half-width) | 95 % CI | Median |
|---|---|---|---|---|---|---|---|---|
| contr. | V0 | latency_ms | 30 | 932,3 | 104,2 | 38,9 | [893,4; 971,2] | 951,7 |
| contr. | V1 | latency_ms | 30 | 919,0 | 88,7 | 33,1 | [885,9; 952,1] | 946,7 |
| contr. | V2 | latency_ms | 30 | 925,9 | 95,4 | 35,6 | [890,3; 961,5] | 943,1 |
| contr. | V3 | latency_ms | 30 | 921,8 | 92,7 | 34,6 | [887,1; 956,4] | 953,1 |
| contr. | V3 | + t_receipt_verify_ms | 30 | 941,4 | 92,7 | 34,6 | [906,7; 976,0] | 973,1 |
| contr. | V3cc | latency_ms | 30 | 917,4 | 126,1 | 47,1 | [870,3; 964,4] | 917,3 |
| contr. | V3cc | + t_receipt_verify_ms | 30 | 919,3 | 126,1 | 47,1 | [872,2; 966,4] | 919,3 |
| default | V0 | latency_ms | 30 | 915,4 | 127,6 | 47,6 | [867,7; 963,0] | 935,4 |
| default | V3 | latency_ms | 30 | 931,8 | 88,2 | 32,9 | [898,9; 964,7] | 947,3 |
| default | V3 | + t_receipt_verify_ms | 30 | 951,5 | 88,1 | 32,9 | [918,6; 984,4] | 966,8 |

Source: `experiments/analysis/v3_e2_latency.csv`. Raw data:
`experiments/results/e2_controlled_V0-V1-V2-V3_20261201T145001Z-737839.csv`,
`e2_default_V0-V3_20261201T145926Z-474d3f.csv`, `e2_controlled_V3cc_20261201T150422Z-2d6d05.csv`.

**Table E2-2. Welch t tests, latency_ms (difference = b − a), ms**

| WiFi | a → b | Difference | 95 % CI of the difference | t | df | p |
|---|---|---|---|---|---|---|
| contr. | V0 → V1 | −13,3 | [−63,3; +36,8] | −0,53 | 56,6 | 0,60 |
| contr. | V1 → V2 | +6,9 | [−40,7; +54,5] | 0,29 | 57,7 | 0,77 |
| contr. | V2 → V3 | −4,1 | [−52,7; +44,5] | −0,17 | 58,0 | 0,87 |
| contr. | V0 → V3 | −10,5 | [−61,5; +40,5] | −0,41 | 57,2 | 0,68 |
| default | V0 → V3 | +16,4 | [−40,4; +73,3] | 0,58 | 51,6 | 0,56 |
| contr. | V3 → V3cc | −4,4 | [−61,7; +52,9] | −0,15 | 53,3 | 0,88 |
| contr. | V3 → V3cc (+ verify) | −22,1 | [−79,4; +35,2] | −0,77 | 53,3 | 0,44 |
| V0: contr. → default | – | −16,9 | [−77,2; +43,4] | −0,56 | 55,8 | 0,58 |
| V3: contr. → default | – | +10,0 | [−36,7; +56,8] | 0,43 | 57,9 | 0,67 |

Source: `experiments/analysis/v3_e2_welch.csv` (which also holds the component tests).

**Table E2-2b. v3 overhead by component, compared with V0 (95 % CI, Welch–Satterthwaite), ms**

| WiFi | Quantity | Estimate | 95 % CI |
|---|---|---|---|
| contr. | inside latency_ms: `merchant_ms`(V3) − `cpu_countersign_ms`(V0) | **+12,2** | [+10,5; +13,9] |
| contr. | + gateway receipt signing (after t4; E3) | +17,3 | [+15,6; +19,0] |
| contr. | + receipt check on the device (until the device “knows”) | +36,9 | [+35,2; +38,6] |
| contr. | *for comparison: end-to-end Welch, latency_ms(V3) − latency_ms(V0)* | *−10,5* | *[−61,5; +40,5]* |
| default | inside latency_ms | **+11,0** | [+10,6; +11,4] |
| default | + receipt signing + check | +35,7 | [+35,3; +36,2] |
| default | *end-to-end Welch* | *+16,4* | *[−40,4; +73,3]* |

Source: `experiments/analysis/v3_e2_overhead.csv`. The gateway signs the receipt after it has the transaction receipt,
i.e. after t4. `latency_ms` subtracts the gateway time t4…t6, so receipt signing is **not** in `latency_ms`.
It enters only the time until the device learns the result. The component estimate is ≈ 30 times more precise
than the end-to-end comparison and falls inside its interval. It shows that v3 adds ≈ +12 ms to `latency_ms` and
≈ +37 ms until confirmation on the device (pure-Python ECDSA). The spec's forecast “+20–40 ms” matches
the latter quantity. Assumption: the other paths (RPC, chain) do not differ between variants; E2-3 shows this.

**Table E2-3. Components, mean ± 95 % CI half-width, ms (n = 30 unless stated otherwise)**

| Component | V0 | V1 | V2 | V3 | V3cc | V0 default | V3 default |
|---|---|---|---|---|---|---|---|
| Device signing (`signing_ms`) | 13,71 ± 0,19 | 13,85 ± 0,20 | 13,86 ± 0,23 | 13,75 ± 0,21 | **2,63 ± 0,21** | 13,97 ± 0,24 | 13,96 ± 0,24 |
| Network, both directions (`network_ms`) | 13,53 ± 2,58 | 12,43 ± 1,95 | 12,46 ± 2,02 | 14,81 ± 2,51 | 11,43 ± 1,33 | 12,53 ± 2,50 | 12,11 ± 2,71 |
| Gateway → merchant (`merchant_ms`) | – | 26,55 ± 2,42 | 28,19 ± 3,57 | 25,35 ± 1,69 | 24,39 ± 0,65 | – | 24,23 ± 0,40 |
| Merchant countersigning on the device (v2, CPU) | 13,14 ± 0,06 | – | – | – | – | 13,25 ± 0,07 | – |
| TLS handshake (first request only; n = 6 / 10) | – | – | 10,39 ± 0,42 | 9,84 ± 0,94 | 10,40 ± 0,32 | – | 10,14 ± 0,58 |
| Gateway up to broadcast (t3 − t2) | 685,8 ± 18,7 | 709,9 ± 22,9 | 707,3 ± 20,9 | 701,7 ± 23,1 | 697,3 ± 35,5 | 686,7 ± 27,2 | 693,3 ± 15,9 |
| Chain (t4 − t3) | 206,0 ± 31,4 | 182,7 ± 32,8 | 192,2 ± 32,2 | 191,4 ± 32,7 | 205,9 ± 27,5 | 188,8 ± 32,9 | 212,4 ± 28,6 |
| Receipt check on the device (`t_receipt_verify_ms`) | – | – | – | 19,61 ± 0,14 | **1,95 ± 0,04** | – | 19,67 ± 0,13 |
| Gateway receipt signing | not recorded in E2 rows | – | – | E3: 5,09 ± 0,06 (n = 200); E5: 4,84 | – | – | – |

Sources: `experiments/analysis/v3_e2_components.csv`; gateway signing –
`experiments/analysis/v3_e3_components.csv` and `experiments/analysis/throughput_v3.json`.
Each component is computed on a single clock, so clock offset does not enter it.
`network_ms` = device round-trip time − gateway (t6 − t2). It is a residual, so it can be slightly
negative (min. −3,7 ms). `signing_ms` – monotonic t1 − t0. The earlier `measurements.md` table
used the wall-clock difference, which for the v3 variants is ≈ 0,3 ms larger (`docs/ai_errors.md` #26).

**V3 + coincurve compared with V3 (controlled WiFi):** signing −11,12 ms [−11,41; −10,83],
p = 4·10⁻⁶⁰; receipt check −17,66 ms [−17,80; −17,51], p = 1·10⁻⁵⁷. Overall latency did not change
statistically significantly (−4,4 ms, p = 0,88). The network component differed by −3,4 ms (p = 0,019); this
is one of many component tests, so it is treated as chance.

**Interpretation.** The differences between variants are much smaller than the confidence intervals. Latency is set by
the gateway's work up to broadcast (≈ 0,7 s; mostly RPC) and the chain (≈ 0,2 s). **Hypothesis “full v3
adds +20–40 ms” neither confirmed nor rejected:** the 95 % CI of the V0 → V3 difference, [−61,5; +40,5] ms, contains both
0 and +20–40 ms. With n = 30 and SD ≈ 90–100 ms an effect of that size cannot be resolved. At the component level v3
adds the merchant round trip (≈ 25 ms on the gateway path) and gateway receipt signing (≈ 5 ms), but removes the v2
countersigning on the device (13,1 ms). The receipt check (19,6 ms) is done after t4, so it enters only
“+ t_receipt_verify_ms”. **Hypothesis “TLS with keep-alive < 1 ms per voucher, handshake only
on the first request” confirmed as far as the resolution allows:** the V1 → V2 network difference is +0,03 ms
[−2,72; +2,77]; the handshake (≈ 10 ms) happens before the first voucher, in a separate trial
connection.

### E2 additionally – check of the default WiFi and false refusals of the first voucher

**Table E2-4. Distribution of the network component (`network_ms`), ms**

| WiFi | Variant | Sample | n | Median | p90 | Max. | Spikes > 100 ms |
|---|---|---|---|---|---|---|---|
| contr. (power saving `disable`) | V0 | all | 30 | 12,4 | 22,8 | 30,7 | 0 |
| contr. | V3 | all | 30 | 13,7 | 24,1 | 26,2 | 0 |
| default (power saving `enable`) | V0 | all | 30 | 12,6 | 22,7 | 24,9 | 0 |
| default | V3 | all | 30 | 12,8 | 20,4 | 26,7 | 0 |
| default | V0 | first vouchers | 10 | 13,8 | 19,5 | 22,6 | 0 |
| default | V3 | first vouchers | 10 | 7,8 | 12,0 | 20,2 | 0 |
| *results-v1, default (2026-10-14)* | *v1* | *all* | *30* | *17,8* | *437,1* | *518,4* | *11* |

Sources: `experiments/analysis/v3_e2_network.csv`. The last row is computed from
`experiments/results/m5_base-sepolia_wifi_20261014T150030Z-880a87.csv`; its mean, 145,7 ms, is in
`experiments/analysis/summary.csv`.

**Table E2-5. False `meter_mismatch` refusals of honest vouchers**

| WiFi | Variants with the merchant meter | First voucher of a session | 95 % upper bound (one-sided, Clopper–Pearson) | Later vouchers | 95 % upper bound |
|---|---|---|---|---|---|
| contr. | V1, V2, V3, V3cc (each) | 0/6 | 39,3 % | 0/24 | 11,7 % |
| contr. | V1+V2+V3+V3cc together | 0/24 | 11,7 % | 0/96 | 3,1 % |
| default | V3 | **0/10** | **25,9 %** | 0/20 | 13,9 % |

Source: `experiments/analysis/v3_e2_first_voucher.csv` (which also holds the two-sided 95 % bounds). V0 is not included:
it has no merchant meter, so its 0/n shows nothing.

**Was the first-voucher test exposed to spikes? No.** In all 60 default-WiFi rows there was not a single
network spike > 100 ms (max. 26,7 ms). The maximum of the ten V3 first vouchers is 20,2 ms. So
0/10 shows only that without spikes there were no false refusals (≤ 25,9 % with 95 % probability). **This
result does not confirm that the 0,25 s timing allowance withstands the 187–518 ms wake-up spikes** that were
seen in the results-v1 default configuration (11/30 > 100 ms). Possible reasons why there were no spikes;
they were not tested:
(1) the results-v1 “default” configuration also had the `ondemand` governor, whereas today it was
`performance`;
(2) before the first voucher the device calls `GET /channel`, which wakes the radio;
(3) other router or link conditions.
The first reason was tested by an additional session (below).

**Table E2-6. Truly default Pi configuration: power saving on AND the `ondemand`
governor (V3, n = 30, batches of 3, new channel, 2026-12-01 20:57–21:00 UTC)**

| Quantity | Contr. V3 | Truly default V3 | Difference (Welch, 95 % CI) | p |
|---|---|---|---|---|
| latency_ms | 921,8 ± 34,6 | 950,0 ± 43,6 (median 942,4, max. 1 338,8) | +28,3 [−26,3; +82,8] | 0,30 |
| latency_ms + receipt check | 941,4 ± 34,6 | 982,2 ± 45,9 | – | – |
| Device signing, ms | 13,75 ± 0,21 | **18,77 ± 3,58** (max. 39,0) | +5,0 [+1,4; +8,6] | 0,008 |
| Receipt check on the device, ms | 19,60 ± 0,14 | **32,20 ± 6,33** (max. 58,5) | +12,6 [+6,3; +18,9] | 0,0003 |
| network_ms: median / p90 / max. | 13,7 / 24,1 / 26,2 | 14,3 / 17,5 / 21,3 | −1,1 [−3,9; +1,6] (means) | 0,42 |
| Spikes > 100 ms (all / first vouchers) | 0/30 / 0/6 | **0/30 / 0/10** | – | – |
| False `meter_mismatch`: first / later | 0/6 / 0/24 | **0/10** (95 % bound 25,9 %) / 0/20 (13,9 %) | – | – |

Sources: `experiments/results/e2_truedefault_V3_20261201T205743Z-658765.csv` (the column `wifi_setting`
records `default`; in all 30 rows `wifiPowersave = enable`, `cpuGovernor = ondemand`; `ondemand` is
the default after the Pi reboot at 20:50:57 UTC, 6 min. before the session);
`experiments/analysis/v3_e2_latency.csv`, `v3_e2_components.csv`, `v3_e2_network.csv`,
`v3_e2_first_voucher.csv`, `v3_e2_welch.csv` (rows `truedefault`).

**Interpretation.** The `ondemand` governor reproduces the results-v1 CPU effect: signing slows down and
spreads out, as in the results-v1 default session (30,8 ms). There are still no network spikes. So
the results-v1 11/30 spikes **are not explained by power saving and the governor alone**. The remaining
untested causes: `GET /channel` wakes the radio before the first voucher; other router or
5 GHz link conditions; that day's environment. The first-voucher test met no spikes in this session either, so
0/10 again shows only ≤ 25,9 % without spikes. Clock: Pi − PC +580 ms (the PC clock drifted away from NTP again).
`latency_ms` and the components are measured on a single clock, so this does not affect them.

**Table E2-7. Artificial first-request delay (`tc netem` on outgoing traffic of the Pi's `wlan0`, only
for the first voucher of a session; V3, hold path, 3 vouchers 2 s apart; each trial a separate channel
that the merchant had not yet seen since its restart; 2026-12-01 21:31–21:42 UTC)**

| Delay | Refused (`meter_mismatch`) | Exact 95 % CI | First-voucher round-trip time, median |
|---|---|---|---|
| 0 ms | 0/10 | 0–31 % | 91 ms |
| 100 ms | 0/10 | 0–31 % | 352 ms |
| 200 ms | 0/10 | 0–31 % | 651 ms |
| 225 ms | 0/3 | 0–71 % | 721 ms |
| 250 ms | 0/3 | 0–71 % | 764 ms |
| 275 ms | 1/3 | 1–91 % | 808 ms |
| 300 ms | **8/10** | 44–97 % | 866 ms |
| 500 ms | **10/10** | 69–100 % | 1 265 ms |

Sources: `experiments/results/e2_delay_fresh_20261201T213145Z.csv`, `e2_delay_fresh_20261201T214007Z.csv`;
summary `experiments/analysis/v3_e2_delay.csv`; refusal counts `v3_e2_delay_refusals.csv`.

**Interpretation.**
- **Threshold ≈ 0,3 s.** Refusals begin at 275 ms (1/3), and from 300 ms they are the majority (8/10). This matches the
  design: for the second voucher the allowance is 3,66 Wh + 1,1 % of the session energy ≈ 4,37 Wh. At the maximum permitted
  rate (14,66 Wh/s) that is ≈ 0,30 s. In the refusals the shortfall was 4 475–4 624 mWh, while 4 364–4 372 was allowed.
  Near the threshold the outcome is decided by the meters' ±0,5 % error.
- **It is always the SECOND voucher that is refused.** The first one matches, because the merchant starts the window one tick before
  the request it received. So the E2 metric “first-voucher refusals” (`run == 1`) **could not
  catch** this effect. The correct metric is session-level refusals. The E2 conclusion still stands: in E2 there were
  no refusals of any voucher (E2-5, E2-6).
- **Only delay in the direction Pi → gateway → merchant matters** (the device's send or gateway work before
  the merchant request, as in #16). Delay on the response path does not shift the window. The results-v1 spikes were
  on the response path (gateway → Pi; the access point buffered the response for a dozing radio), and today's
  ping spikes reached 106–177 ms. So power-saving spikes of the size measured are unlikely to cause
  false refusals. They would be caused by a ≥ 0,3 s delay of the device's send or of the gateway at the start of a session.

**Table E2-8. The same 300 ms delay over 10 consecutive sessions on ONE (“aged”) channel**

| Sessions | Result | Shortfall / allowance (mWh) |
|---|---|---|
| 1–6 | accepted (all 3 vouchers) | – |
| 7–10 | refused at the second voucher | 28 770–29 395 / 27 220–28 131 |

Sources: `experiments/results/e2_delay_aged_20261201T214148Z.csv`, `experiments/analysis/v3_e2_delay_aged.csv`.
Channel `0x6AEf…4E97`; the merchant's channel total ≈ 2,1 kWh.

On an aged channel the allowance is larger (1,1 % of the channel total), so the first 6 sessions passed. However,
each accepted delayed session leaves a shortfall of ≈ 4,5 Wh in the channel total (this is the #15 design: channel
totals are compared). Meanwhile a short 3-voucher session raises the allowance by only ≈ 0,3 Wh. After 6 sessions the accumulated
honest shortfall exceeded the allowance, and the channel started refusing honest vouchers. A refused voucher
is not recorded, so the shortfall remains, while the allowance grows by only ≈ 0,3 Wh per session. In real charging sessions
last minutes and the allowance grows much faster, but the design **does not forgive** timing errors – they accumulate.

### E3 – channel mode, 200 ticks

| | v3 (hold path: TLS, merchant, receipts) | v2 baseline (vouchers stay on the device) |
|---|---|---|
| Signing, ms | 13,66 ± 0,03 (n = 200) | 13,6 per tick |
| Round-trip time device → gateway, ms | 49,31 ± 0,57 (median 48,50, max. 94,04) | – (no network) |
| Gateway → merchant, ms | 24,04 ± 0,16 | – |
| Gateway receipt signing, ms | 5,09 ± 0,06 | – |
| Receipt check on the device, ms | 19,77 ± 0,05 | – |
| Refused | 0/200 | – |
| `close()` gas / total fee, wei | 127 563 / 1 402 613 148 889 | 168 626 / 1 443 593 857 903 |
| Gas per tick (compared with 200 × settle) | 637,8 (117,6× less) | 843,1 (89,0× less) |

Sources: `experiments/analysis/v3_e3_components.csv`; `experiments/results/e3_v3_20261201T143539Z.csv`,
`.log`; `experiments/results/e3_v2_20261201T144256Z.log`; summary in `docs/measurements.md`.

The device time per tick grows from ≈ 13,6 ms to ≈ 82,7 ms. This is the sum of the means: 13,66 + 49,31 +
19,77. That is ≈ 6 times more, but still ≪ the 2 s tick. **Hypothesis “large relative change,
absolute change – tens of ms ≪ 2 s” confirmed.** Of the ≈ 69 ms increase, ≈ 24 ms (≈ 35 %) is the merchant
round trip and ≈ 20 ms (≈ 29 %) the pure-Python receipt check.

### E4 – security attacks (declaring an excessive quantity)

**Table E4-1. Local study (anvil, simulated clock, 2 s ticks, a new channel for each
trial, 5 repetitions; all 5 agreed)**

| Size | Early (3rd voucher, ≈ 83 Wh) | Late (50th voucher, ≈ 1,4 kWh) |
|---|---|---|
| +0,5 % | accepted | accepted |
| +1 % | accepted | accepted |
| +2 % | accepted | merchant |
| +5 % | accepted | merchant |
| +8 % | merchant | gateway |
| +15 % | merchant | gateway |
| +30 % | gateway | gateway |
| +100 % | gateway | gateway |

Source: `experiments/results/e4_local_20261201T141819Z.csv`.

**Table E4-2. Live study, a new channel for EACH trial (Base Sepolia, Pi, hold path,
3 repetitions, random order)**

| Size | Early (3rd voucher, ≈ 43 Wh) | Late (50th voucher, ≈ 0,41 kWh) |
|---|---|---|
| +2 % | accepted ×3 | accepted ×2, merchant ×1 |
| +8 % | accepted ×3 | gateway ×2, merchant ×1 |
| +30 % | merchant ×3 | gateway ×3 |

Sources: `experiments/results/e4_livefresh_20261201T153047Z.csv`, summary
`experiments/analysis/v3_e4_live_fresh.csv`; the channels and their opening tx –
`experiments/results/e4_fresh_channels.json`. After the trials all 18 channels have `paid = 0` and `nonce = 0`
on chain: no transaction was sent.

Live vouchers were sent every 0,5 s, so “early” and “late” correspond to less energy than locally.
Hence +8 % early (≈ 3,4 Wh) fits within the merchant's ≈ 4,1 Wh allowance and is accepted, although locally
(83 Wh) it is refused. +2 % late is at the threshold: refused when the difference was +8 543 mWh, while ±8 194 is allowed.
+8 % late is refused by both layers; which answers first depends on a few percent of bucket headroom.
Live, the refusing layers match the local ones when the energy point is the same. The local study's
pattern (“a small excess fits within the allowance, a medium one is stopped by the merchant, a large one by the gateway”)
is confirmed.

**Table E4-3. The first live study – ORDER-DEPENDENT, the cells cannot be compared
(`docs/ai_errors.md` #23)**

| Size | Early | Late |
|---|---|---|
| +2 % | accepted ×3 | accepted ×3 |
| +8 % | accepted ×3 | accepted ×1, merchant ×2 |
| +30 % | merchant ×3 | merchant ×3 |

Source: `experiments/results/e4_live_20261201T151211Z.csv`. All 18 trials ran on one “aged”
channel (≈ 6,8 kWh after E2), in increasing order. The merchant compares channel totals, so the accepted excesses
accumulated and used a shared ≈ 78–97 k mWh allowance. This study shows only that on an aged channel the total
accepted excess is bounded by the channel-level allowance. The gateway refused nothing, because the aged channel's
bucket was full.

### E5 – gateway throughput (single core, N = 1000, no chain)

| Step | ms per voucher |
|---|---|
| device signature check | 6,007 |
| policy (F2) | 0,117 |
| merchant signature check | 5,979 |
| gateway countersigning | 4,851 |
| encoding | 0,866 |
| receipt signing (F5) | 4,840 |
| **baseline (v2 path)** | **17,704 (56 vouchers/s)** |
| **gateway v3** | **22,661 (44 vouchers/s)** |
| (merchant countersigning CPU, runs on the Pi) | 4,970 |

Sources: `experiments/analysis/throughput_v3.json`, `throughput_gateway_v3.csv`. v2 result
(`throughput_gateway.csv`, 2026-10-15): 19,00 ms, 53 vouchers/s.

v3 adds +4,96 ms per voucher (+28 %): 56 → 44 vouchers/s, −21,9 %. **Hypothesis “≈ +5 ms, ≈ −20 %
vouchers/s” confirmed.** The merchant round trip (≈ 24 ms over the network) is waiting, not gateway CPU, so it is not in this
figure. The practical limit remains the RPC: ≈ 0,7 s on the gateway path, E2-3.

### E6 – profiles: not done

F6 was not implemented, so there are no `toll`, `sensor_data` or `agent_compute` sessions on Base Sepolia.
The hypothesis “gas for all profiles matches `ev_charging`” was not tested. Analytically: the contract and the `Voucher`
structure do not change across profiles, so `settle` gas should differ only by calldata bytes. This is a forecast,
not a result.

### E7 – merchant on another device: not done

There was no second device (other than the gateway PC). In all measurements `merchant_location = pi_separate_process`.

---

## 4. Updated security table

| # | Case | Test / trial | Where refused | Reason / result | Live? |
|---|---|---|---|---|---|
| a | A stolen Pi with the device and merchant keys signs a voucher for the whole deposit | `test_stolenPiCannotRedirectFunds` (`contracts/test/Payout.t.sol`) | contract | the funds go only to `payout`; the attacker gets nothing. In v3 the merchant key is not in the Pi device program (F3) | locally; deployment check v3-S2 |
| b | Attempt to change `payout` | `test_noFunctionCanChangePayout`, `test_setterCallReverts`, `test_funderCannotSubstituteItsOwnPayout`, `test_consentSignedByNonMerchantReverts`, `test_expiredConsentReverts`, `test_consentForAnotherDeploymentReverts`, `test_consentFromAnotherChainReverts` | contract | there is no function to change it; `open()` without a valid merchant consent reverts | locally |
| c | Implausible quantity | `test_implausible_rate`, `test_forged_far_apart_timestamps_are_rejected` (`gateway/test_policy.py`); E4 | gateway | `implausible_rate` (HTTP 422, no tx sent) | **yes**: v3-S1 (30 min. of energy); E4-2 (+30 % late 3/3, +8 % late 2/3) |
| d | `serviceRef` does not match the fields | `test_serviceRef_mismatch` (gateway), `test_serviceRef_must_match_the_fields` (merchant) | gateway (and merchant) | `serviceRef_mismatch` | locally |
| e | Meter mismatch (excessive but physically possible quantity) | `test_device_over_reporting_is_refused_meter_mismatch`, `test_merchant_meter_mismatch_reaches_the_device_and_sends_nothing`; E4 | merchant | `meter_mismatch` | **yes**: v3-S2 (+8 %), v3-S3 (+10 Wh), E4-2 (+30 % early 3/3) |
| e′ | Excess within the tolerance (≤ 1,1 % + ≈ 3,66 Wh) | E4-1, E4-2 | **nowhere** | accepted – documented residual risk, bounded at channel level (#15) | **yes**: +2 % and +8 % early accepted |
| f | Forged gateway response | `test_forged_response_signed_by_another_key_is_detected`, `test_response_for_a_different_nonce_is_detected` (`gateway/test_receipt.py`) | device | signature not from the pinned gateway, or fields do not match → tick “unconfirmed” | locally |
| g | HTTP request to the TLS port / wrong certificate | `test_plain_http_to_the_tls_port_is_rejected`, `test_client_pinned_to_another_ca_cannot_connect`, `test_tls12_clients_are_refused`, `test_mtls_server_refuses_a_client_without_a_certificate`, `test_device_transport_with_a_wrong_ca_fails_instead_of_falling_back` (`shared/test_tls.py`) | TLS layer (gateway / merchant / device) | no connection is established, no HTTP fallback | **yes**: v3-S3 deployment check (HTTP, TLS 1.2, other CA, no client certificate – refused) |
| h | Agent budget exceeded | `test_budget_exceeded` (`gateway/test_policy.py`), `test_budget_code_reaches_the_api` | gateway | `budget_exceeded` | **no**: mechanism only; the `agent_compute` profile is not implemented (F6) |

All tests pass at the same HEAD: `forge test` 75/75, pytest 278 (`docs/measurements.md`, “Report
step”). The v2 security cases (gateway signature only, forged device signature, replay,
non-monotonic amount, expired deadline, another channel, another chainId) still hold: the old tests are
unchanged and pass.

---

## 5. Threat model: what it addresses and what it does not

| Measure | What it addresses | What it does not address |
|---|---|---|
| TLS 1.3 + pinned CA, mTLS to the merchant | A third party on the network cannot see or alter the traffic; no HTTP fallback | A compromised endpoint (gateway or merchant) |
| Signed gateway response (F5) | A third party cannot forge “settled” | A lying gateway that holds the key. Only `scripts/verify_onchain.py` through another RPC node detects it (210/210 E2 rows confirmed) |
| `payout` + consent (F1) | A stolen merchant or device key cannot redirect funds; the funder cannot write in its own address | Funds paid to `payout` for an excessive quantity are lost to the funder (see below) |
| Plausibility check (F2) | Quantity above the physical power limit; `serviceRef`/amount mismatch | Quantity “oracle” problems within the plausibility bounds; a colluding gateway |
| Merchant meter (F3) | Device excess above 1,1 % + 0,25 s; channel-level bound | A dishonest merchant: it is the payee and would sign the excess. With an honest merchant, excess within the allowance remains (E4 e′) |
| **Not addressed** | | Relay attacks (a forwarded voucher); a lying gateway (except via `verify_onchain`); the oracle within plausibility bounds; **keys physically on the same Pi**: the merchant is another Linux user on the same device, so an attacker with root would reach both keys (the funds would still go only to `payout`) |

Source: `docs/decisions.md` (F3 “Honest-merchant assumption”, F5 “Limitation”).

---

## 6. Profile compatibility

| Scenario | Unit | Who confirms the unit | Status |
|---|---|---|---|
| EV charging (`ev_charging`, `ev_charging_scaled`) | kWh (mWh) | merchant meter (the station) | **tested**: E2–E4, Base Sepolia |
| Road tolls (`toll`) | road segment | operator (e.g. segment sensors) | analytical only (F6 not implemented) |
| Selling sensor data (`sensor_data`) | reading | merchant = the sensor, `first_signer = seller` | analytical only |
| An AI agent buys compute (`agent_compute`) | request | server; budget via `max_amount_per_window` | analytical only (budget mechanism tested locally, E4 h) |
| “Fast lane” through an operator | segment / access | operator | analytical only |
| Direct V2V without an operator | – | no independent meter | **no**: the model requires a third signer independent of the device |

---

## 7. Economic viability: smallest tick value at which the fee is ≤ 1 %

Prices and the ETH/EUR rate – the fixed 2026-10-14 median data (2 228,86 EUR/ETH). v3 gas = that
table's gas + the Δ of the E1 real transactions. The Base L1 data fee is left at v2: `settle` calldata did not change in v3,
while `open` is longer in v3, so its L1 fee is slightly underestimated (≈ 0,15 % of the `open` cost).

| Chain | Scheme | Gas per tick v2 / v3 | Fee per tick v3, EUR | **Min. tick value v3, EUR** | (v2, EUR) |
|---|---|---|---|---|---|
| Base L2 | settle every tick | 77 217 / 77 836 | 0,00104709 | **0,105** | 0,104 |
| Base L2 | channel, 200 ticks, close/200 | 717,9 / 637,5 | 0,00000856 | **0,00086** | 0,00096 |
| Base L2 | channel, 200 ticks, (open+close)/200 | 1 467,7 / 1 531,9 | 0,0000205 | **0,0021** | 0,0020 |
| Ethereum L1 | settle every tick | 77 229 / 77 848 | 0,0202 | **2,02** | 2,00 |
| Ethereum L1 | channel, close/200 | 717,8 / 637,5 | 0,000165 | **0,0165** | 0,0186 |
| Ethereum L1 | channel, (open+close)/200 | 1 467,7 / 1 531,8 | 0,000397 | **0,040** | 0,038 |

Sources: `experiments/analysis/v3_economics.csv` (`experiments/analyze_v3.py`), prices
`experiments/analysis/costs_2026-10-14.csv/.json`, Δ – E1. Method check: the v2 rows match the
published 2026-10-14 table (€0,0010388 per settle, €9,63·10⁻⁶ per tick at close/200).

v3 barely changed the cost. In channel mode the cheaper `close` even lowers the cost once `open` is already covered;
counting `open`, v3 is ≈ 4 % more expensive. The deciding factor remains the scheme: the tick value must be
≥ 0,105 EUR when every tick is settled on L2, and ≥ 0,002 EUR when a 200-tick channel is used.

---

## 9. Open questions and what did not work

1. **F6 / E6 / E7 not done** (other profiles, merchant on another device). F7 done:
   `scripts/setup_contracts_lib.sh`, `scripts/verify_build.py`, README and `docs/replication.md`;
   the `results-v3` tag not yet created. The check showed that the libraries installed during M0 are not the exact
   tag versions (#30). Bytecode compiled with the tag versions is identical to the deployed v3.
2. **E2 sample too small for the spec's hypothesis (+20–40 ms):** the CI half-width is ≈ 33–48 ms. To resolve 20 ms,
   several times more repetitions per variant, or a paired design, would be needed.
3. **The default WiFi caused no spikes, even with `ondemand` (E2-6).** The risk of first-voucher false refusals
   under 187–518 ms spikes remains unmeasured. Next step: artificially induce a delay
   on the first request (e.g. `tc netem` on the Pi interface) or longer pauses without `GET /channel` before the voucher.

   **Direct ping test, by the results-v1 method (2026-12-01 21:11–21:13 UTC, no ETH).** PC → Pi `wlan0`,
   one ping every 3 s, 10 for each setting.

   | Power saving | 10 pings, ms | > 100 ms |
   |---|---|---|
   | on | 177, 6, 109, 58, 5, 106, 6, 110, 5, 113 | 5/10 |
   | off | 7, 7, 7, 6, 6, 6, 6, 8, 7, 7 | 0/10 |
   | *results-v1 (2026-10-14), on* | *16, 7, 5, 6, 5, 447, 507, 505, 7, 479* | *4/10* |
   | *results-v1, off* | *5, 6, 6, 5, 7, 7, 5, 6, 6, 5* | *0/10* |

   Sources: `experiments/results/ping_wifi_20261201T211117Z.csv`; v1 – `docs/measurements.md`,
   “M5 controlled config”.

   **Do the v1 spikes recur? Partly.**
   - The radio “dozing” recurs: a similar share of slow replies (5/10, v1 – 4/10), and with power saving off
     there are no spikes. This again confirms the v1 attribution to power saving.
   - But today the spikes are ≈ 3–4 times smaller: 106–177 ms instead of 447–507 ms.
   - On the payment path there was not a single spike today: 0 of 90 rows with power saving on (E2-4, E2-6).
     Even a 106 ms delay would show in the `network_ms` column as > 100 ms.

   The Pi software has not changed since 2026-09-20 (kernel, firmware,
   NetworkManager, wpasupplicant), so not between v1 and today either. The 5 GHz connection profile is the same.
   The difference is most likely on the access-point side (beacon/DTIM settings, firmware)
   or in the radio environment. This is **not established**.

   Why the ping test shows spikes and the payment path does not is also not established. The PC starts the ping, so
   the access point has to buffer the packet for a dozing radio. The Pi starts the payment, and its radio is
   awake while sending. But on the v1 payment path there were spikes (11/30) with the same traffic pattern,
   so this explanation alone is not sufficient.

   **Conclusion for the study:**
   - The size of the v1 spikes depends on the environment and is not a stable property of the Pi.
   - The risk of first-voucher false refusals during spikes remains unmeasured.
   - The most reliable way to measure it is controlled delay injection (`tc netem`), not
     relying on the router's behaviour.

   **Measured later (E2-7, E2-8):** with `tc netem` the threshold is ≈ 0,3 s of device → gateway delay on the first
   request of a session (0/10 at 200 ms, 8/10 at 300 ms). The refusal is always the second voucher.
   Response-path spikes (as in v1) do not shift the window. The risk – accumulated shortfalls on an aged channel.
4. **Gateway receipt signing is not recorded in the E2 rows** (there are E3 and E5 figures). If an E2
   component is needed, `run_batch` must record `receiptSignMs`.
5. **The V0 gateway banner** showed the v3 contract address (the results-v2 code prints the `.env` file value –
   the same kind of bug as #21). All 60 V0 transactions were checked on chain: the recipient is the v2
   contract `0xb746…4bF9`. No effect on the data.
6. **Items left after the day (for the author's decision):**
   (a) the one-time V0 “legacy merchant” key was deleted on 2026-12-01 (`docs/measurements.md`, “Follow-up”). `sed -i` does not safely
   overwrite old SD-card blocks; the key was meant for the testnet only.
   (b) 18 E4 channels with a 5·10¹² wei deposit each remain locked (9·10¹³ wei in total). They can be returned with
   `close()`.
   (c) Ethereum Sepolia E1 controls and a new EUR table with a real v3 mainnet simulation
   (`experiments/costs.py`) not done; section 7 uses the 2026-10-14 prices with the E1 Δ.
7. **Comparison with the single-signature channel:** settle() gas and the single-signature gateway work need a new measurement.
8. The first E4 live study (E4-3) is left as is, with a note; the clean repetition is E4-2.
9. **The merchant's state is kept only in memory** (`docs/decisions.md`, “Merchant state is in memory
   only”). Channel totals, session windows, the list of finished sessions and the last signatures are in a Python
   dictionary. When the Pi rebooted at 2026-12-01 20:50:57 UTC, the merchant “forgot” all channels. Consequences:
   - the cross-session reconciliation bound resets (#15): every restart again allows
     ≈ 3,66 Wh + 1,1 %;
   - an aged channel's allowance shrinks to that of a new channel, so honest timing noise
     becomes more likely to be refused;
   - session identifiers and the signatures of repeated submissions are forgotten.
   Fix (not implemented): keep the state in an SQLite database in the merchant's directory, writing
   it together with each countersignature. Restoring the state from the chain alone (`paid`) is not enough, because
   hold-path vouchers do not reach the chain.
10. **Timing errors accumulate on a channel** (E2-8). Channel-level comparison (#15) does not forgive an honest
    delay at the start of a session. Repeating a ≥ 0,3 s delay in short sessions, an honest channel after a few
    sessions starts refusing vouchers and recovers slowly. Possible fixes (proposals, untested):
    - the merchant anchors the window on the device's t0, bounded by the merchant's clock ± a permitted deviation;
    - separate the timing allowance from the channel total;
    - compute the allowance over a longer window.
    Each of them must be reconciled with the #15 reconciliation bound.
