# Gateway-relayed IoT micropayments on an Ethereum L2 — research artefact

Artefact for an anonymous submission. A Raspberry Pi 4 signs EIP-712 payment vouchers; a gateway
relays them to a 3-of-3 `PaymentChannel` contract on Base Sepolia (L2) or Ethereum Sepolia (L1) and pays
the gas. Funds are released only with the device, gateway and merchant signatures, and only to a payout
address fixed when the channel is opened. The device never holds chain state or ETH, and the gateway
cannot move funds on its own signature.

Testnets only. No mainnet keys, funds or transactions; the mainnet-priced cost table uses read-only RPC.

## Where the paper's numbers come from

| Paper | Contract | Data | Report / analysis |
|---|---|---|---|
| Table III, Fig. 2: latency L2 vs L1 (pre-Denim) | v2 | `experiments/results/` (v1 sessions) | `experiments/analyze.py` → `experiments/analysis/` |
| Dedicated vs public RPC, Table IV: finality (pre-Denim) | v2 | `experiments/results/` (v2 sessions) | `experiments/analyze.py` |
| Throughput, K = 1–8 parallel channels (pre-Denim) | v2 | `experiments/results/` (v2 sessions) | `experiments/analyze.py` |
| Table V top: ablation of the off-chain protections (post-Denim) | v3 | `experiments/results/` (v3 E2) | `experiments/analyze_v3.py`, `docs/report_v3.md` |
| Over-reporting by the device (post-Denim) | v3 | `experiments/results/` (v3 E4) | `docs/report_v3.md` |
| Table V bottom: service profiles; Table VII: 45 violation trials (post-Denim) | v3 | `experiments/results/v31_*` | `experiments/analyze_v3_1.py`, `docs/report_v3_1.md` |
| Table VI: mainnet-priced cost; 3-of-3 vs single-signature gas | v3 | `experiments/analysis/v3_1_*` | `experiments/p4_costs.py` |
| Gateway work per voucher (single-sig / v2 / v3) | v3 | `experiments/analysis/v3_1_*` | `experiments/p5_throughput.py` |
| Unit tests (75) and abuse cases | v3 | `forge_test_output.txt` | `contracts/test/` |
| Invariant suite (I1–I6, 400,000 calls) and mutation check (9/9) | v3 | `experiments/results/invariant_*`, `mutation_*` | `docs/invariants.md` |

"v2" is the 3-of-3 contract without the payout address (funds go to the merchant's signing address);
"v3" adds the immutable payout with the merchant's signed consent. Base Sepolia moved from 2 s to 200 ms
blocks (Denim upgrade) on 2026-10-21: v2 data are pre-Denim, v3 data are post-Denim, and the two are not
compared as like-for-like (see the paper, Section IV).

## Layout

| Path | What |
|---|---|
| `contracts/` | Foundry project: `PaymentChannel.sol`, `VoucherLib.sol`; unit tests incl. the gateway-abuse suite; invariant handler and properties; `test/baseline/SingleSigChannel.sol` is a test-only single-signature baseline for the gas comparison |
| `shared/voucher.py` | canonical EIP-712 voucher, shared by device and gateway |
| `device/` | runs on the Pi: key generation, agent, simulated meter, HTTP(S) transport, `run_batch.py` |
| `gateway/` | FastAPI gateway: verify, policy (service profile, token bucket), ask the merchant, co-sign, submit, signed receipt |
| `merchant/` | merchant/attestor service (own process and Linux user on the Pi, own meter, mTLS); deployment in `docs/merchant-deploy.md` |
| `config/service_profiles.json` | service profiles `ev_charging`, `toll`, `sensor_data` (seller-first), `agent_compute`, and their `*_scaled` testnet variants |
| `scripts/` | `setup_contracts_lib.sh` (pinned Solidity libraries), `verify_build.py`, `m2_setup.py`, `gateway_serve.py`, `make_certs.sh`, `verify_onchain.py` (independent RPC check), `clock_probe.py`, live gateway attack |
| `experiments/` | pre-Denim: `runner.py`, `analyze.py`, `costs.py`, `throughput.py`; v3: `e2_stack.py`, `e2_run.py`, `e4_sweep.py`, `e4_live_fresh.py`, `analyze_v3.py`; service profiles: `p1_stack.py`, `runner_v3_1.py`, `p3_violations.py`, `rate_attestors.py`, `p4_costs.py`, `p5_throughput.py`, `preflight_v3_1.py`, `analyze_v3_1.py` |
| `docs/` | reports, specifications, replication guide, invariant-suite description |

## Reproduce

**Contract only (no hardware, no keys):**

```bash
bash scripts/setup_contracts_lib.sh --verify   # pinned forge-std v1.16.2 and OpenZeppelin v5.7.0, build
(cd contracts && forge test -vv)               # unit tests, abuse cases, payout cases
```

The invariant campaign, its reproducibility profile and the mutation check are described, with their
exact commands and settings, in [`docs/invariants.md`](docs/invariants.md).

**Full testbed.** Prerequisites: Python 3.11, Foundry, a gateway machine (a Windows PC in our runs) and a
Raspberry Pi 4 on the same LAN (Ethernet and WiFi), SSH access to the Pi, testnet ETH for the gateway and
funder keys.

```bash
# gateway machine
python -m venv venv && venv/Scripts/pip install -r requirements.txt   # venv/bin/ on Linux/macOS
cp .env.example .env          # fill in RPC, chain id and testnet keys; see comments in the file

# Pi (clone of this repository, same commit as the gateway machine)
python -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python device/keygen.py --write-env   # key generated on the Pi, never leaves it

# gateway machine: deploy the contract and open the Pi's channel, then start the gateway
python scripts/m2_setup.py --device-address 0xTHE_PI_ADDRESS
python scripts/gateway_serve.py                  # --env-file .env.sepolia for the L1 baseline
```

Before each session: chrony on the Pi and a synced clock on the gateway machine (`w32tm /resync` on
Windows). The reported latency uses one clock per interval and does not depend on clock
synchronisation; the clock offset is logged only as a diagnostic. For the "controlled" configuration,
turn WiFi power save off and set the Pi's CPU governor to `performance` (it resets on reboot). The runner
records both per row.

Pre-Denim flow (v2 contract):

```bash
python experiments/runner.py --transport eth  --n 30   # one CSV per session in experiments/results/
python experiments/runner.py --transport wifi --n 30
python experiments/runner.py --experiment tp --transport wifi --n 30 --gap-min 0 --gap-max 0   # sequential throughput

python experiments/analyze.py                    # summary.csv, tests.csv, figures
python experiments/costs.py --date 2026-10-14    # mainnet-priced cost table (read-only RPC)
python experiments/throughput.py                 # 3-of-3 vs single-signature baseline
python scripts/h2_live.py                        # live attack from the gateway (expected to revert)
```

The v3 setup (merchant service, certificates, consent-based `open()`), the v3 experiments and the
service-profile experiments are in [`docs/replication.md`](docs/replication.md).

## Not included

Bluetooth transport (no adapter); energy in joules (no power meter; CPU time is reported as a proxy);
the merchant on a separate device (it runs on the Pi under a separate Linux user); finality after the
Denim upgrade; unilateral channel close.
