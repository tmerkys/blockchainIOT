# Replication guide — prototype v3 (`results-v3`) and v3.1

How to rebuild the v3 prototype and rerun its experiments (E1–E5) from a clean clone of the
`results-v3` tag. Results v1/v2 are reproduced from their own tags (`results-v1`, `results-v2`); the
code has no legacy modes. Every run actually made is in `docs/measurements.md`; design decisions are
in `docs/decisions.md`; the report is `docs/report_v3.md`.

Testnets only. Never print, log or commit a private key: every key-moving command in
`docs/merchant-deploy.md` checks counts, never values.

## 0. Hardware and accounts
- Gateway PC (Windows in the reported runs; Linux works) with Python 3.11 and Foundry
  (forge 1.8.1, solc 0.8.36 used). Raspberry Pi 4 on the same LAN (WiFi; Ethernet optional), SSH
  alias `iotpay-pi`, chrony on the Pi.
- Testnet ETH on Base Sepolia for the funder/gateway key. E2 (210 settles) + E3 + E4 live cost
  ≈ 1.6e14 + 1.2e14 wei on 2026-12-01; **read the L1 data fee on the day** (it moved ~770× between
  2026-11-30 and 2026-12-01, `docs/ai_errors.md` #10).

## 1. Build the contracts (PC)
```bash
python -m venv venv && venv/Scripts/pip install -r requirements.txt     # venv/bin/ on Linux
bash scripts/setup_contracts_lib.sh --verify
(cd contracts && forge test)                                             # 75 tests
venv/Scripts/python -m pytest -q gateway merchant device shared experiments   # 278 tests
```
`setup_contracts_lib.sh` installs forge-std **v1.16.2** (`bf647bd…`) and OpenZeppelin **v5.7.0**
(`cab1993…`) into the gitignored `contracts/lib/`, refuses a moved tag, builds, and with `--verify`
compares the runtime bytecode with the deployed v3 contract
`0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8` (immutables and CBOR metadata masked; read-only RPC).
Expected: `IDENTICAL … 10335 / 10335 bytes`.

## 2. Pi: device
```bash
git clone <repo> ~/iotpay && cd ~/iotpay && git checkout --detach results-v3
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python device/keygen.py --write-env       # device key generated on the Pi, never leaves it
echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor   # resets on reboot
sudo nmcli connection modify "<wifi>" 802-11-wireless.powersave 2 && sudo nmcli connection up "<wifi>"   # 2 = off
```
The device `.env` must not contain `MERCHANT_PRIVATE_KEY` (the agent refuses to start if it does).

## 3. Certificates, merchant service, gateway
1. `scripts/make_certs.sh --gateway-ip <PC IP> --merchant-ip <Pi IP>` on the PC (IP SANs; fixed
   DHCP reservations). On Windows restrict `certs/` with `icacls` (`docs/merchant-deploy.md`, F4).
2. Merchant service on the Pi as its own user, key only in `/etc/iotpay-merchant` (700), mTLS on
   :8100: follow `docs/merchant-deploy.md` sections 1–5 and "F4".
3. PC `.env` from `.env.example`: RPC (one node for every compared session; the reported runs used
   `base-sepolia-rpc.publicnode.com`), gateway/funder keys, `MERCHANT_ADDRESS`, `MERCHANT_URL`
   (https), `PAYOUT_ADDRESS` (a wallet whose key is on neither machine), TLS paths.
4. Deploy and open (the merchant service signs the `OpenTerms` consent over mTLS):
   `python scripts/m2_setup.py --device-address <Pi address>`; put `CHANNEL_ADDRESS`,
   `VERIFYING_CONTRACT`, `GATEWAY_URL` (https), `GATEWAY_ADDRESS`, `DEVICE_TLS_CA` in the Pi's `.env`.
5. `python scripts/gateway_serve.py` → `GET /health`: `status ok`, `merchantLink.tls = mtls`.

## 4. Before every session
- Clocks: Pi `chronyc tracking` (|offset| < 1 ms); PC `w32tm /resync` (admin); then
  `python scripts/clock_probe.py` and record the Pi − PC offset. Reported latency is measured on the
  Pi's clock alone; the decomposition uses each row's own offset.
- Governor `performance` and WiFi power saving as the condition requires (the runners refuse a
  mismatch and record both per row).

## 5. Experiments (commands as run on 2026-12-01)
| ID | Command | Output |
|---|---|---|
| E1 | `python experiments/e1_onchain.py --yes` | `e1_base-sepolia_*.csv` |
| E2 setup | `python experiments/e2_stack.py provision --legacy-merchant <throwaway addr>`; `… pi-config`; `… start` | `e2_channels.json`; gateways :8010–8013 |
| E2 | `python experiments/e2_run.py --wifi controlled --variants V0,V1,V2,V3 --n 30 --batch 5 --seed 101`; `--wifi default --variants V0,V3 --batch 3 --seed 102`; `--wifi controlled --variants V3cc --seed 103` | `e2_*.csv` |
| E3 | Pi: `device/run_channel.py --ticks 200 --realtime --csv experiments/results/e3_v3_<utc>.csv` (v2: from the `results-v2` checkout) | `e3_*.csv/.log` |
| E4 local | `python experiments/e4_sweep.py --local --sizes 0.5,1,2,5,8,15,30,100 --reps 5` | `e4_local_*.csv` |
| E4 live | `python experiments/e4_live_fresh.py provision --max-spend-wei <budget>`; `… gateway start`; `… run --seed 104`; `… gateway stop` | `e4_fresh_channels.json`, `e4_livefresh_*.csv` |
| E5 | `python experiments/throughput.py --part gateway_v3` | `throughput_gateway_v3.csv`, `throughput_v3.json` |
| check | `python scripts/verify_onchain.py --csv <settle CSV> --rpc-var BASE_SEPOLIA_DEDICATED_RPC_URL` (a node the gateway does not use) | confirmed / mismatch per row |
| stats | `python experiments/analyze_v3.py` | `experiments/analysis/v3_*.csv` |

V0 (legacy v2) runs from `results-v2` worktrees (PC `../iotpay-v2` with `contracts/lib` installed,
Pi `~/iotpay-v2`) on the v2 contract with a throwaway merchant key that exists only for that run;
delete it afterwards (`docs/measurements.md`, "V0 legacy merchant key deleted").

Order rules learned on the day (`docs/decisions.md`, "Experiment day design"): never send held
vouchers on a channel before its settle-path batches; sessions on one channel at least one tick
apart; E4 live needs a fresh channel per trial (`docs/ai_errors.md` #23).

## 6. Not reproducible from the repository alone
Gas *prices* and L1 data fees (re-read on the day; gas *units* are stable), the RPC node's latency,
the WiFi environment, and the PC clock's NTP state. That is why every number in the report is
paired with its date, commit and source file.

## 7. v3.1 — service profiles and experiment day P1–P6 (commands as run on 2026-12-02)
Branch `v3.1-profiles` (tag `results-v3.1` once the author has committed and tagged). Report
`docs/report_v3_1.md`; plan and pre-flight checklist `docs/experiment-day-v3_1.md`; decisions D1–D4 and the
P3 sizing in `docs/decisions.md` ("v3.1 G4"). Tests on this tree: `pytest -q` 409 passed (1 skipped),
`forge test` 75/75.

**Pi merchant roles** (in addition to §3): `cd ~/iotpay && sudo sh deploy/setup_v3_1_merchants.sh` adds
`iotpay-merchant@{toll,sensor,agent,sensorfault}` (:8110, :8120, :8130, :8121), each its own key in its own
env file (an existing file and key are kept; only addresses are printed). Only `sensorfault` gets
`MERCHANT_SENSOR_FAULT=1` (D2); the script fails if any Pi env file has `MERCHANT_RATE_SWITCH`. Re-run it
after any change to `merchant/` (it copies the code to `/opt/iotpay-merchant/app` and restarts all five).

**Offline (no Pi, no testnet ETH):**
| ID | Command | Output |
|---|---|---|
| P4 | `python experiments/p4_costs.py` (Ethereum via eth.drpc.org, Base via mainnet.base.org, at blocks 26192178 / 52604441; read-only) | `experiments/analysis/v3_1_p4*.{csv,json}` |
| P5 | `python experiments/p5_throughput.py` (never `throughput.py --part gateway`: it overwrites a results-v2 file) | `v3_1_p5*.{csv,json}` |
| #40 | `python experiments/check_ai40_deposit.py` | `v3_1_ai40_check.json` |
| P4 follow-up | `python experiments/p4_baseline_compare.py` (temporary Foundry project from `results-v2` + working tree, builds checked byte-identical, `eth_simulateV1` at the P4 blocks, local `anvil --steps-tracing`) | `v3_1_p4_baseline_compare.{json,_gas.csv}` |
| Denim check | `python experiments/denim_t4_check.py` (files only: block period, `headAtReceipt` vs receipt block, `t5 − t4` per Base data set) | `v3_1_denim_t4_check.csv` |

**Dry run first (anvil):** `python experiments/g4_dryrun.py up`, then the live sequence below with
`G4_CONFIG` pointing at the dry config it writes, then `g4_dryrun.py down`.

**Live, one block at a time, never in parallel** (each block starts with the pre-flight, which also runs
`experiments/preflight_v3_1.py` for rule 11 and writes `g4_check_*.json`):
```bash
python experiments/p1_stack.py sync-pi          # same code hash on PC and Pi (stashes Pi changes, never discards)
python experiments/p1_stack.py start --pairs ev,toll,sensor,agent,sensorfault
python experiments/p1_stack.py pi-config         # per-pair overlays ~/iotpay/.env.g4.<pair> on the Pi
python experiments/p1_stack.py check --block P1
python experiments/runner_v3_1.py provision --block P1 --max-spend-wei 2500000000000000
python experiments/runner_v3_1.py p1 --rounds 10 --batch 3 --seed 2026120201 --max-spend-wei 2300000000000000
python experiments/p1_stack.py check --block P6 --pairs ev
python experiments/runner_v3_1.py provision --block P6 --max-spend-wei 600000000000000
python experiments/runner_v3_1.py p6 --n 30 --seed 2026120206 --max-spend-wei 600000000000000
python experiments/runner_v3_1.py close --block P1
python experiments/runner_v3_1.py close --block P6
python experiments/p1_stack.py check --block P2
python experiments/runner_v3_1.py provision --block P2 --max-spend-wei 300000000000000
python experiments/runner_v3_1.py p2 --ticks 50 --seed 2026120202 --max-spend-wei 300000000000000
# P3: PC-side "attestor agrees" instances (throwaway keys, 127.0.0.1 only), then their gateways
python experiments/rate_attestors.py up
python experiments/p1_stack.py start --pairs tollrate,agentrate
python experiments/p1_stack.py pi-config
python experiments/p1_stack.py check --block P3 --pairs toll,agent,sensorfault,tollrate,agentrate
python experiments/p3_violations.py provision --reps 3 --max-spend-wei 1000000000000000
python experiments/p3_violations.py run --seed 2026120203
python experiments/rate_attestors.py down        # stops them and deletes the throwaway key files
python experiments/p3_violations.py verify --rpc-var BASE_SEPOLIA_DEDICATED_RPC_URL   # D4: paid = 0, nonce = 0
python scripts/verify_onchain.py --rpc-var BASE_SEPOLIA_DEDICATED_RPC_URL --csv experiments/results/v31_P1_<utc>.csv   # and P6; closes with --tx per close row
python experiments/p1_stack.py stop
python experiments/analyze_v3_1.py              # G5: experiments/analysis/v3_1_p{1,2,3,6}*, v3_1_g5.json
```
Spend on 2026-12-02: 0.001147 ETH in total (0.000198 of it P3 deposits left locked by design, D4); the
per-block split is in `docs/measurements.md`. Rules learned (`docs/ai_errors.md` #45–#48): size every P3
trial against every layer, including the device's whole-second timestamps; restart a merchant only before
a block (its channel state is in memory); re-check the chain's block period before predicting throughput
(Base Sepolia: 2.0 s until the Denim upgrade on 2026-10-21 18:00 UTC, 0.20 s after it; `t4` was a Flashblocks
pre-confirmation before Denim and a canonical-block receipt after it, and finality was measured only before it).

## 8. Invariant tests and mutation check (2026-12-08)
Branch `foundry_tests`; description, properties I1–I6 and limits in `docs/invariants.md`. Local only (no
chain, no keys). From the repository root, with `contracts/lib` installed (§1):
```bash
python scripts/invariant_run.py                    # fast: default profile, 256 runs x depth 50, random seed (~40 s)
python scripts/invariant_run.py --profile paper --out experiments/results/invariant_paper_<YYYY-MM-DD>.txt
                                                   # paper: 2,000 runs x depth 200, fuzz seed 0x5eed2026
python scripts/invariant_run.py --profile paper-repro --out experiments/results/invariant_paper_repro_<YYYY-MM-DD>_a.txt     --keep-stats experiments/results/invariant_paper_repro_<YYYY-MM-DD>_a_stats.jsonl
                                                   # as paper, fuzz dictionary off: byte-identical between runs
python scripts/mutation_check.py --matrix --out experiments/results/mutation_<YYYY-MM-DD>.md
                                                   # M1–M9 on a temporary copy; contracts/src is never written
```
`invariant_run.py` wraps `FOUNDRY_PROFILE=<profile> forge test --match-path 'test/invariant/*' -vv` and
then `scripts/invariant_coverage_check.py`, which fails if successful open/settle/close or any attack mode
falls below its floor; it exits 0 only if both pass. Plain `forge test` also runs the invariant suite
(fast profile) next to the 75 unit tests: 76 tests in total.
