# Experiment day — runbook for the main v3 session

> **Superseded in part (2026-12-01):** the day runs the interleaved design in `docs/decisions.md` ("Experiment day design"): all gateways side by side via `experiments/e2_stack.py`, E2 via `experiments/e2_run.py`, no V0-repeat, WiFi only. The preconditions and budget below still apply.

Order: **E4 sweep (local)** → **E2: V0 → V1 → V2 → V3 → V0-repeat** (each under both WiFi
settings) → **E3** → **E5** → *optional* **V3 + coincurve** → **E4 live (2–3 sizes)**.
Everything on Base Sepolia, one RPC node (publicnode), one day. Prepared 2026-12-01 at commit
`c29`; re-tag the commit you actually run (`git tag v3-day-<date>`) and record it in every
`docs/measurements.md` entry.

> **Not everything below exists yet.** Steps marked **[TO BUILD]** need code before the day
> (section 0). Commands for them are the *proposed* interface, not something you can run now.

---

## 0. Build before the day (blocking)

| # | What | Why it blocks | Proposed interface |
|---|---|---|---|
| B1 | **E4 sweep script** | Nothing sends graded over-reports yet; the smoke tests did single ones by hand. | `experiments/e4_sweep.py --sizes 0.5,1,2,5,8,15,30,100 --positions early,late --reps 5 [--live]`; hold path only; CSV `e4_*.csv` |
| B2 | **Receipt switch** | Since F5 the gateway always signs receipts (4.8–6.8 ms) and the device always verifies (≈ 19.7 ms on the Pi). Without a switch, V1 and V2 already contain V3's cost and the ablation is wrong. | gateway `GATEWAY_RECEIPTS=0`; device `VERIFY_RECEIPTS=0` (column `receipt` = `off`) |
| B3 | **Variant support in the runner** | `runner.py --experiment` accepts only `m5`/`tp`/`v2` prefixes and has no variant column. | `--experiment v3 --variant V1` → prefix `v3_`, column `variant`, `wifiPowersave` already recorded |
| B4 | **V0 merchant key** (decision needed) | V0 is the legacy v2 flow, where the device countersigns with the merchant key, but F3 removed that key from the device on purpose. | V0 uses a **dedicated throwaway "legacy merchant" key**, only on the v2 contract (which needs no consent), set in a V0-only overlay on the Pi and deleted afterwards. The real merchant key stays in `/etc/iotpay-merchant`. |
| B5 | **E3 per-voucher CSV** | `device/run_channel.py` prints hold round-trip statistics but writes no rows. | `run_channel.py --csv experiments/results/e3_<...>.csv` (per voucher: t0, t1, rtt, merchant_ms, receipt, t_receipt_verify_ms) |
| B6 | **E5 v3 variants** | `experiments/throughput.py` measures the v2 relayer only. | `throughput.py --gateway-variants base,policy,merchant,receipt,all --n 1000` (local, no chain) |

Also before the day: commit the uncommitted `shared/test_tls.py` skip, tag, and bring the Pi to the
tag (`git fetch origin && git checkout --detach <tag>`; the Pi can fetch from GitHub).

---

## 1. Preconditions checklist (≈ 45 min, the morning of)

**Network**
- [ ] **Fixed IPs** (DHCP reservations on the router): PC `<GATEWAY_IP>`, Pi WiFi
  `<PI_IP>`, Pi Ethernet: reserve its address too (`ssh iotpay-pi ip -br addr show eth0`).
  The certificates' IP SANs are `<GATEWAY_IP>` (gateway) and `<PI_IP>` (merchant); if an
  address changes, regenerate (`docs/merchant-deploy.md` F4).
- [ ] Router still **WPA2-PSK only** (WPA2/WPA3 transition mode breaks the Pi's WiFi).
- [ ] **Ethernet cable plugged in.** `runner.py` needs both Pi links up, because it switches between
  them (smoke test v3-S1 could not use it because `eth0` had no carrier):
  `ssh iotpay-pi 'ip -br link show eth0'` → `UP`.
- [ ] Windows firewall allows inbound TCP 8000 (gateway) on the PC.

**Pi performance settings** (the governor resets on every reboot; set after the last reboot)
```bash
ssh iotpay-pi 'echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor'   # you: needs sudo
ssh iotpay-pi 'cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'                            # → performance
```
**WiFi power saving** (E2 runs every variant under both settings)
```bash
ssh iotpay-pi 'nmcli -g NAME,TYPE connection show --active'          # the WiFi connection name, e.g. "iotpay-wifi"
ssh iotpay-pi 'sudo nmcli connection modify "iotpay-wifi" 802-11-wireless.powersave 2 && sudo nmcli connection up "iotpay-wifi"'   # 2 = OFF (controlled)
ssh iotpay-pi 'sudo nmcli connection modify "iotpay-wifi" 802-11-wireless.powersave 3 && sudo nmcli connection up "iotpay-wifi"'   # 3 = ON (default)
ssh iotpay-pi 'iw dev wlan0 get power_save'                         # verify: "Power save: off" / "on"
```
(`sudo nmcli` is allowed for the remote session; reconnecting WiFi takes ≈ 10 s, so wait for
`ping -c 3 <GATEWAY_IP>` before starting a batch.)

**Clocks** (latency crosses two clocks; required before every session, see `docs/replication.md`)
```bash
ssh iotpay-pi 'chronyc tracking | grep -E "System time|Leap"; chronyc sources | head'   # |offset| < 1 ms
# PC (PowerShell as admin):
w32tm /resync
w32tm /stripchart /computer:time.cloudflare.com /samples:5 /dataonly                  # offsets within a few ms
```
Record both offsets in `docs/measurements.md`.

**One RPC node:** publicnode for everything (E1 and the smoke tests used it). PC `.env`
`RPC_URL` host = `base-sepolia-rpc.publicnode.com`; every runner call gets
`--expect-provider publicnode`.

**Services and config**
```bash
ssh iotpay-pi 'systemctl is-active iotpay-merchant; sudo journalctl -u iotpay-merchant -n 3 --no-pager'   # active, https
ssh iotpay-pi 'cd ~/iotpay && git rev-parse --short HEAD && grep -E "^(VERIFYING_CONTRACT|CHANNEL_ADDRESS|GATEWAY_URL|GATEWAY_ADDRESS|SERVICE_PROFILE)=" .env'
ssh iotpay-pi 'grep -c "^MERCHANT_PRIVATE_KEY=" ~/iotpay/.env'                                         # 0
python scripts/gateway_serve.py          # PC, venv; prints https://0.0.0.0:8000 (device link: tls)
```
Then `GET /health` → `status ok`, `paymentChannel 0xA389…6ad8`, `merchantLink.tls = mtls`.

**Editing env files on the PC:** since the ACL change they are `(R,W)` for your account only, with
no delete right. Tools that save by writing a new file and renaming it (`sed -i`, some editors)
fail. Edit in place (Notepad, VS Code) or grant delete temporarily:
`icacls .env /grant "${env:USERNAME}:(M)"` … `icacls .env /remove:g "${env:USERNAME}" /grant:r "${env:USERNAME}:(R,W)"`.

**Testnet ETH** (gateway key = funder): see §4. Check:
```bash
python -c "import sys; sys.path.insert(0,'.'); from pathlib import Path; from web3 import Web3; from scripts.e2e_m1 import load_env; e=load_env(Path('.env')); w=Web3(Web3.HTTPProvider(e['RPC_URL'])); print(w.eth.get_balance(e['GATEWAY_ADDRESS']))"
```

---

## 2. Run order, commands, durations

### Block A — E4 sweep, local (≈ 30 min) **[TO BUILD: B1]**
anvil + a local merchant service + a local TLS gateway (as in the F4 end-to-end).
```bash
python experiments/e4_sweep.py --sizes 0.5,1,2,5,8,15,30,100 --positions early,late --reps 5
```
Output: which layer refused each size (gateway `implausible_rate` / merchant `meter_mismatch` /
none). Use it to pick the 2–3 live sizes for Block G.

### Block B — fund and open the day's channels (≈ 15 min)
```bash
# v3 channel for V1–V3 (and V3+coincurve), on the v3 contract; consent comes from the merchant over mTLS
python scripts/m2_setup.py --device-address 0x8E0EF096D41166B7E5585498E3b6dDe4C843FDA8 \
    --contract 0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8 --deposit-eth 0.00003
# → put the printed CHANNEL_ADDRESS into the Pi's ~/iotpay/.env (and the PC .env, written by the script)
```
V0's v2 channel is opened in Block C.

### Block C — E2 V0 (legacy v2), both WiFi settings (≈ 35 min) **[TO BUILD: B4 decision]**
V0 runs the **results-v2 code on both machines**, on the **already deployed v2 contract
`0xb746…4bF9`**. Its runtime bytecode was verified identical to the `results-v2` build, so it is not
redeployed (saves ≈ 3.4e13 wei; redeploy instead if you prefer it literal).
```bash
# PC: a results-v2 worktree with the libs copied in, its own env (v2 contract, a NEW v2 channel whose
# merchant is the throwaway legacy key from B4), plain HTTP gateway on :8000. Stop the v3 gateway first.
git worktree add --detach ../iotpay-v2 results-v2 && cp -r contracts/lib ../iotpay-v2/contracts/lib
# Pi: a second checkout at results-v2 (~/iotpay-v2) with a V0 .env (v2 contract + channel + legacy merchant key)
# then, per WiFi setting:
python experiments/runner.py --transport wifi --n 30 --expect-provider publicnode --experiment v3 --variant V0   # [B3]
```
Afterwards: delete the legacy merchant key from the Pi's V0 env, remove the worktrees, restart the v3
gateway.

### Block D — E2 V1, V2, V3, both WiFi settings (≈ 70 min) **[TO BUILD: B2, B3]**
For each setting (powersave OFF first, then ON; see §1), in this order:

| variant | gateway | merchant link | device | receipts |
|---|---|---|---|---|
| **V1** + separate merchant | `GATEWAY_PLAIN_HTTP=1`, `GATEWAY_MERCHANT_PLAIN_HTTP=1`, `GATEWAY_RECEIPTS=0` | merchant `MERCHANT_PLAIN_HTTP=1` (you: edit `/etc/iotpay-merchant/merchant.env`, `sudo systemctl restart iotpay-merchant`) | `ALLOW_PLAINTEXT_HTTP=1`, `GATEWAY_URL=http://…`, `VERIFY_RECEIPTS=0` | off |
| **V2** + TLS | TLS (default), `GATEWAY_RECEIPTS=0` | mTLS (remove `MERCHANT_PLAIN_HTTP`, restart) | https, `VERIFY_RECEIPTS=0` | off |
| **V3** + signed response (= full v3) | TLS, receipts on | mTLS | https, verify on | on |

```bash
python experiments/runner.py --transport wifi --n 30 --expect-provider publicnode --experiment v3 --variant V1
# … V2, V3 likewise
```
≈ 2 min per 30-run batch (2–4 s gaps + ≈ 1 s latency), plus ≈ 5–8 min of switching per variant
(merchant restart, gateway restart, WiFi reconnect).

### Block E — E2 V0-repeat (≈ 15 min)
As Block C, n = 10 per WiFi setting, to show drift over the day.

### Block F — E3 channel mode, v2 vs v3 (≈ 30 min) **[TO BUILD: B5]**
```bash
# v3: every voucher on the hold path (TLS, merchant, receipts), one close
ssh iotpay-pi 'cd ~/iotpay && ./venv/bin/python device/run_channel.py --ticks 200 --realtime --csv experiments/results/e3_v3_<stamp>.csv'
# v2 baseline: results-v2 checkout (vouchers stay on the device, one close)
ssh iotpay-pi 'cd ~/iotpay-v2 && ./venv/bin/python device/run_channel.py --ticks 200 --realtime'
```
200 × 2 s ≈ 6.7 min each, plus setup.

### Block G — E5 gateway throughput, local (≈ 25 min) **[TO BUILD: B6]**
```bash
python experiments/throughput.py --gateway-variants base,policy,merchant,receipt,all --n 1000
```
Single core, no chain; compare with v2's 19.00 ms / 53 vouchers/s.

### Block H — optional: V3 + coincurve, separate venv (≈ 30 min)
```bash
ssh iotpay-pi 'cd ~/iotpay && python3 -m venv venv-coincurve && ./venv-coincurve/bin/pip install -r <device requirements> coincurve'
# run V3 again with the device on venv-coincurve (both WiFi settings, n = 30); never pool with V3
```

### Block I — E4 live, 2–3 sizes (≈ 10 min) **[TO BUILD: B1]**
```bash
python experiments/e4_sweep.py --live --sizes <from Block A> --positions early,late --reps 3
```
Hold path: no transactions.

**Total ≈ 5 h** plus build time for §0, and longer if a WiFi reconnect or a restart misbehaves. Do
Blocks C–E (E2) without a break: they must share the day and the RPC node.

---

## 3. After each block
- One `docs/measurements.md` entry: commit, conditions (powersave, governor, chrony offsets, RPC
  host), CSV file names, anything odd.
- E2 analysis (planned in `docs/decisions.md`): latency_ms **and** latency_ms + t_receipt_verify_ms;
  false `meter_mismatch` rate on each session's first voucher vs later ones, per WiFi setting.
- `python scripts/verify_onchain.py --csv <file> --rpc-var BASE_SEPOLIA_DEDICATED_RPC_URL` for every
  settle CSV (independent node; read-only).

---

## 4. Testnet ETH budget (today's fees, not E1's)

Fee inputs measured **2026-12-01**: gas price 6,000,000 wei; L1 data fee per settle **1.20e12 wei**
(oracle at 13:44 UTC for a real settle tx) to **1.49e12 wei** (the same tx when sent at 11:4x UTC,
smoke test v3-S1). Budgeted at the higher value. Gas from E1: settle 77,957; open 178,868;
close_only 127,515. Deploy/open L1 fees scaled from E1's ratios (deploy ≈ 14×, open ≈ 0.68× a
settle's L1 fee).

| item | count | per item (wei) | total (wei) |
|---|---|---|---|
| E2 settles: 4 variants × 2 WiFi × 30, + V0-repeat 2 × 10 | 260 | 4.68e11 exec + 1.49e12 L1 ≈ 1.96e12 | 5.1e14 |
| V3 + coincurve (optional), 1 setting × 30 | 30 | 1.96e12 | 5.9e13 |
| opens (v3 E2, v2 V0, E3 v3, E3 v2, spare) | 5 | 1.07e12 + 1.0e12 ≈ 2.1e12 | 1.1e13 |
| closes (E3 v2 + v3) | 2 | 7.7e11 + 1.5e12 ≈ 2.3e12 | 4.6e12 |
| energy paid to payout (scaled price 1.4e12 wei/kWh): E2/coincurve ≈ 290 × 7.8e10, E3 2 × 7.8e12 | — | — | 3.9e13 |
| E4 live, E5, E4 local | 0 | hold path / no chain / anvil | 0 |
| **subtotal** | | | **≈ 6.2e14** |
| margin ×1.5 (the L1 fee moved ~770× between yesterday and today) | | | **≈ 9.3e14 wei (0.00093 ETH)** |

Gateway (= funder) balance at 13:44 UTC: **2.73e14 wei**. **Top up at least ≈ 6.6e14 wei
(0.00066 ETH) from a Base Sepolia faucet before the day**, and re-read the L1 fee that morning: at
E1's fee (1.9e9 per settle) the same plan costs only ≈ 1.8e14.
If V0 redeploys the v2 contract instead of reusing it: + ≈ 3.4e13
(2,037,870 gas ≈ 1.2e13 exec + ≈ 2.1e13 L1).
