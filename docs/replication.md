# Replication guide — prototype v3 (`results-v3`)

How to rebuild the v3 prototype and rerun its experiments (E1–E5) from a clean clone of the
`results-v3` tag. Results v1/v2 are reproduced from their own tags (`results-v1`, `results-v2`); the
code has no legacy modes. Every run actually made is in `docs/measurements.md`; design decisions are
in `docs/decisions.md`; the report is `docs/report_v3.md`.

Testnets only. Never print, log or commit a private key: every key-moving command in
`docs/merchant-deploy.md` checks counts, never values.

## 0. Hardware and accounts
- Gateway PC (Windows in the thesis runs; Linux works) with Python 3.11 and Foundry
  (forge 1.8.1, solc 0.8.36 used). Raspberry Pi 4 on the same LAN (WiFi; Ethernet optional), SSH
  alias `magis-pi`, chrony on the Pi.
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
git clone <repo> ~/magis && cd ~/magis && git checkout --detach results-v3
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python device/keygen.py --write-env       # device key generated on the Pi, never leaves it
echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor   # resets on reboot
sudo nmcli connection modify "<wifi>" 802-11-wireless.powersave 2 && sudo nmcli connection up "<wifi>"   # 2 = off
```
The device `.env` must not contain `MERCHANT_PRIVATE_KEY` (the agent refuses to start if it does).

## 3. Certificates, merchant service, gateway
1. `scripts/make_certs.sh --gateway-ip <PC IP> --merchant-ip <Pi IP>` on the PC (IP SANs; fixed
   DHCP reservations). On Windows restrict `certs/` with `icacls` (`docs/merchant-deploy.md`, F4).
2. Merchant service on the Pi as its own user, key only in `/etc/magis-merchant` (700), mTLS on
   :8100: follow `docs/merchant-deploy.md` sections 1–5 and "F4".
3. PC `.env` from `.env.example`: RPC (one node for every compared session; the thesis used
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

V0 (legacy v2) runs from `results-v2` worktrees (PC `../magis-v2` with `contracts/lib` installed,
Pi `~/magis-v2`) on the v2 contract with a throwaway merchant key that exists only for that run;
delete it afterwards (`docs/measurements.md`, "V0 legacy merchant key deleted").

Order rules learned on the day (`docs/decisions.md`, "Experiment day design"): never send held
vouchers on a channel before its settle-path batches; sessions on one channel at least one tick
apart; E4 live needs a fresh channel per trial (`docs/ai_errors.md` #23).

## 6. Not reproducible from the repository alone
Gas *prices* and L1 data fees (re-read on the day; gas *units* are stable), the RPC node's latency,
the WiFi environment, and the PC clock's NTP state. That is why every number in the report is
paired with its date, commit and source file.
