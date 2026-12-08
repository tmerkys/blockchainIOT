# IoT L2 micropayments — thesis prototype

Artifact for the master's thesis *"Blokų grandinės pagrindu veikiantys finansiniai atsiskaitymai tarp
IoT įrenginių"*. A Raspberry Pi 4 signs EIP-712 payment vouchers for a simulated EV-charging session;
a gateway on a laptop relays them to a 3-of-3 `PaymentChannel` contract on Base Sepolia (L2) or
Ethereum Sepolia (L1) and pays the gas. The device never holds chain state or ETH, and the gateway
cannot move funds on its own signature.

- **Spec and hypotheses:** [`CLAUDE.md`](CLAUDE.md) (H1 latency/cost, H2 security/throughput).
- **Lab log — every run, commit and decision:** [`docs/measurements.md`](docs/measurements.md).
- **Results summary for the thesis text:** [`docs/thesis-brief.md`](docs/thesis-brief.md).
- **Results:** tags `results-v1` (H1/H2), `results-v2` (RPC, finality, concurrency) and
  `results-v3` (security revision: payout, policy, merchant service, TLS, signed receipts; report
  [`docs/report_v3.md`](docs/report_v3.md), spec [`docs/prototype_v3_spec.md`](docs/prototype_v3_spec.md)).
  Raw data in `experiments/results/`, statistics and figures in `experiments/analysis/`. Older
  results are reproduced from their tags; the code has no legacy modes.
- **v3.1 (service profiles `toll`, `sensor_data`, `agent_compute`; experiment day P1–P6, 2026-12-02):**
  report [`docs/report_v3_1.md`](docs/report_v3_1.md) (Lithuanian), spec
  [`docs/prototype_v3_1_spec.md`](docs/prototype_v3_1_spec.md), plan
  [`docs/experiment-day-v3_1.md`](docs/experiment-day-v3_1.md). Data `experiments/results/v31_*`,
  analysis `experiments/analysis/v3_1_*`. Tag `results-v3.1` not created yet (author).
- **Replication guide (v3, v3.1):** [`docs/replication.md`](docs/replication.md).

Testnets only. No mainnet keys, funds or transactions; the mainnet cost table uses read-only RPC.

## Layout

| Path | What |
|---|---|
| `contracts/` | Foundry project: `PaymentChannel.sol`, `VoucherLib.sol`, tests incl. the H2 abuse suite; `test/baseline/SingleSigChannel.sol` is a test-only single-signature baseline for the throughput comparison |
| `shared/voucher.py` | canonical EIP-712 voucher, shared by device and gateway |
| `device/` | runs on the Pi: key generation, agent, simulated kWh meter, HTTP transport, `run_batch.py` (experiment leg) |
| `gateway/` | FastAPI gateway: verify, policy (service profile, token bucket), ask the merchant, co-sign, submit, signed receipt |
| `merchant/` | v3 merchant service (own process and Linux user on the Pi, own meter, mTLS); deployment in `docs/merchant-deploy.md` |
| `config/service_profiles.json` | service profiles: `ev_charging`, `toll`, `sensor_data` (seller-first), `agent_compute`, and their `*_scaled` testnet variants |
| `scripts/` | `setup_contracts_lib.sh` (pinned Solidity libs), `verify_build.py`, `m2_setup.py`, `gateway_serve.py`, `make_certs.sh`, `verify_onchain.py`, `clock_probe.py`, H2 live attack |
| `experiments/` | v1/v2: `runner.py`, `analyze.py`, `costs.py`, `throughput.py`; v3: `e2_stack.py`, `e2_run.py`, `e4_sweep.py`, `e4_live_fresh.py`, `analyze_v3.py`; v3.1: `p1_stack.py`, `runner_v3_1.py` (P1/P2/P6), `p3_violations.py`, `rate_attestors.py`, `p4_costs.py`, `p5_throughput.py`, `preflight_v3_1.py`, `analyze_v3_1.py` |

## Reproduce

**Prerequisites:** Python 3.11, Foundry, a Raspberry Pi 4 on the same LAN as the laptop (Ethernet and
WiFi), SSH access to it (`magis-pi` host alias), testnet ETH for the gateway and funder keys.

```bash
# laptop
python -m venv venv && venv/Scripts/pip install -r requirements.txt   # venv/bin/ on Linux/macOS
bash scripts/setup_contracts_lib.sh --verify  # contracts/lib/ is gitignored: pinned forge-std v1.16.2 and
                                              # OpenZeppelin v5.7.0 (tag + commit), build, compare with the
                                              # deployed v3 contract (read-only RPC)
(cd contracts && forge test -vv)
cp .env.example .env          # fill in RPC, chain id and testnet keys; see comments in the file

# Pi (clone of this repo at ~/magis, same commit as the laptop)
python -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python device/keygen.py --write-env   # key generated on the Pi, never leaves it

# laptop: deploy the contract and open the Pi's channel, then start the gateway
python scripts/m2_setup.py --device-address 0xTHE_PI_ADDRESS
python scripts/gateway_serve.py                  # --env-file .env.sepolia for the L1 baseline
```

Before each session: chrony on the Pi and a synced laptop clock (`w32tm /resync` on Windows); for the
"controlled" configuration, WiFi power save off and the Pi's CPU governor set to `performance`
(it resets on reboot). The runner records both per row.

```bash
python experiments/runner.py --transport eth  --n 30   # one CSV per session in experiments/results/
python experiments/runner.py --transport wifi --n 30
python experiments/runner.py --experiment tp --transport wifi --n 30 --gap-min 0 --gap-max 0  # H2 burst

python experiments/analyze.py          # summary.csv, tests.csv, figures
python experiments/costs.py --date 2026-10-14   # mainnet-priced cost table (read-only RPC)
python experiments/throughput.py       # H2: 3-of-3 vs single-signature baseline
python scripts/h2_live.py              # H2: live attack from the gateway (expected to fail)
```

Every session is logged in `docs/measurements.md` with the commit both machines ran. The commands
above are the v1/v2 flow; the v3 setup (merchant service, certificates, consent-based `open()`) and
experiments E1–E5 are in [`docs/replication.md`](docs/replication.md).

## Not included

Bluetooth transport (no adapter), energy in joules (no power meter; CPU time is reported as a proxy),
the regulatory analysis (H3), which is in the thesis text, and v3 E7 (merchant on a separate device).
The v3 F6 profiles (`toll`, `sensor_data`, `agent_compute`) were added in v3.1.
