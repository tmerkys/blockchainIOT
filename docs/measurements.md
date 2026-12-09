
## M1 — local anvil, single run (sanity check, not a real H1 sample)
- Date: 2026-09-14
- Chain: anvil local, --block-time 2, chainId 31337
- Commit: cfa01d42e6f3b7cf55a6ce2855557d5942d0a34e
- Conditions: single device tick, loopback HTTP, single run (N=1 — not yet a real measurement)
- t4-t0 (reported): 168.7 ms
- gasUsed: 109,217
- Note: single run only, landed near a scheduled block boundary by chance.
  Real H1 numbers require N>=30 per condition per M5 — this row exists only
  to confirm the instrumentation and pipeline work end-to-end.

## M2 — device leg on the Raspberry Pi, Ethernet (single run, not a real H1 sample)
- Date: 2026-09-20
- Chain: anvil local, `--block-time 2`, chainId 31337
- Commit: bfd2a0f6484f8cc572d4bc29df6b95599e0f3259 (same commit on both machines)
- Conditions: N=1, transport **Ethernet** (Pi eth0 → laptop, 192.168.32.63 → 192.168.32.54,
  same /24, no intervening switch config), one device tick, `settle()` submitted live
- Topology: device agent on Raspberry Pi 4 (Debian, kernel 6.18.50, Python 3.13.5);
  gateway + anvil on the laptop (Windows 11, Python 3.11.9)
- Contract: `0x71C95911E9a5D330f4D621842EC243EE1343292e`
  channel `0x27B171c149E82DDC2c8a7568C0E742a7050Cd359`, deposit 1 ETH
- tx: `0x4dffdc49a6c9e6a758112c0a6e4511588aaa6def7d4d84a8aec8e7238d551474`, block 185,
  `Settled` nonce 1, cumulativeAmount 3,829,000,000,000 wei

### Latency
| Span | Clock | Value |
|---|---|---|
| signing `t1-t0` | Pi, monotonic | 14.8 ms |
| round trip `t4_dev - t_send` | Pi, monotonic | 1402.1 ms |
| **reported `t4_dev - t0`** | **Pi, monotonic** | **1430.2 ms** |
| build + broadcast `t3-t2` | gateway | 58.0 ms |
| inclusion `t4-t3` | gateway | 1336.3 ms |
| confirmation `t5-t4` | gateway | 1.5 ms |
| network + framing (both legs) | derived, skew-free | 7.8 ms |

### Cost
- gasUsed: 109,229 · effectiveGasPrice: 1,000,000,007 wei · l1Fee: n/a (anvil is not OP-stack)
- Gas paid by the gateway (`0x3C44…93BC`). Pi balance 0 wei, tx count 0 — the device has
  never sent a transaction, which is the invariant H1's cost argument rests on.

### Clock handling — changed at M2, read before comparing to the M1 row
t0 is the Pi's clock and t2–t5 are the laptop's, so the reported number deliberately no
longer crosses that boundary. The gateway holds the HTTP request open until it has the
receipt, so the reply landing on the Pi is the Pi's own observation of "included in a
block"; `t4_dev` is stamped there, on the same monotonic clock as `t0`. **Reported latency
is therefore one clock end to end and carries no skew term.** It over-measures the
gateway's own `t4` by the reply's trip back down the wire (~4 ms here, half of the 7.8 ms
figure), which is the direction that cannot flatter the result.

Gateway spans above are differences among gateway marks only. The network figure is
`rtt − (t4−t2)`: one span measured wholly on each machine, so the offset cancels
(tested against ±500 ms of injected skew in `device/test_marks.py`).

- **Measured clock offset (gateway − device): −4.5 ms**, NTP-style four-timestamp estimate
  from (t_send, t2, t6, t4_dev). Diagnostic only; nothing above is corrected by it.
- Deviation from CLAUDE.md: `chrony` is **not** running on either box. The Pi is synced by
  `systemd-timesyncd` (`NTPSynchronized=yes`), the laptop by w32time — different daemons,
  not a common pinned NTP source. The −4.5 ms offset is consistent with that. This does not
  invalidate the row, because no reported number is a cross-machine difference, but chrony
  against one source should be in place before the M5 runs so the offset column stays
  small and explainable.

### Reading this row
N=1 — instrumentation and topology proof, not an H1 measurement (M5 needs N≥30 per
condition). The total is dominated by `inclusion` (1336 of 1430 ms), which is anvil's
2-second block cadence: a tick arriving uniformly at random within a block period waits
~1 s on average, so ~1.4 s is the expected value here, not an anomaly. The M1 row's 168.7 ms
is the same pipeline landing near a block boundary by luck and the two are **not**
comparable as latency figures. The device-side terms are the ones that carry over: signing
14.8 ms on the Pi and 7.8 ms of Ethernet round trip are real, chain-independent costs.

## M3 — real L2: Base Sepolia, device leg on the Pi, Ethernet (N=1, not an H1 sample)
- Date: 2026-09-20
- Chain: **Base Sepolia (public testnet), chainId 84532**, RPC `https://sepolia.base.org`
- Commit: e57f5cfdc499444a19bb58de1cafc3d0e71a1112 (same commit on both machines)
- Conditions: N=1, transport Ethernet (Pi eth0 192.168.32.63 → laptop 192.168.32.54),
  one device tick, `settle()` submitted live by the gateway
- Contract: [`0xd0D2D1680c17F1F11d246A80fc1E034c3d067766`](https://sepolia.basescan.org/address/0xd0D2D1680c17F1F11d246A80fc1E034c3d067766)
  channel `0x0d8a46e92D7cbf246e1CEA9A04112DBD6570EC02`, deposit 0.0002 ETH

### The M3 "done when": a real `Settled` triggered by the Pi
| tick | tx | block | gasUsed |
|---|---|---|---|
| 1 | [`0x3519002e…19ad84f`](https://sepolia.basescan.org/tx/0x3519002ea34c42f7fbc50af06f1bbe67574545192b3d3685d7251c63319ad84f) | 47067802 | 134,217 |
| 2 (**reference row**) | [`0xdcdf66f4…62e7a92`](https://sepolia.basescan.org/tx/0xdcdf66f4a606611d40277f07288f03d2d6a5a12b44c01bbf04f34033c62e7a92) | 47068142 | 75,029 |

Blockscout mirror (API-readable, no Cloudflare): `https://base-sepolia.blockscout.com/tx/0xdcdf66f4a606611d40277f07288f03d2d6a5a12b44c01bbf04f34033c62e7a92`
— verified `status=success`, `to=0xd0D2…7766`, `gas_used=75029`, so the links are publicly indexed
and not merely present on our own RPC.

Final channel state: `paid` 7,923,020,000,000 wei, `nonce` 2, deposit 200,000,000,000,000 wei.
Pi `0x8E0EF096D41166B7E5585498E3b6dDe4C843FDA8`: **balance 0 wei, transaction count 0** — the
device signed both settlements and has never sent a transaction.

### Latency (tick 2)
| Span | Clock | Value |
|---|---|---|
| signing `t1-t0` | Pi, monotonic | 15.1 ms |
| **reported `t4-t0`** | **Pi, monotonic, skew-free** | **1337.9 ms** |
| gateway build + broadcast `t3-t2` | gateway | 1135.2 ms |
| L2 inclusion `t4-t3` | gateway | 167.8 ms |
| confirmation `t5-t4` | gateway | 1288.2 ms |
| network + framing, both legs | derived, skew-free | 6.3 ms |
| measured clock offset (gateway − device) | diagnostic | −9.0 ms |

**Inclusion on Base Sepolia was 167.8 ms** — the headline is dominated not by the chain but by
`t3-t2` = 1135 ms of *gateway↔public-RPC round trips* (nonce lookup, `eth_estimateGas`, fee
fields, `eth_sendRawTransaction`). That is a property of talking to a shared public endpoint over
the internet, not of the L2. A dedicated RPC (Alchemy/QuickNode key) should cut it sharply and
is the single highest-leverage change before M5.

The 1288 ms `t5-t4` confirmation wait is likewise mostly **RPC pool lag**, not block time:
`CONFIRMATIONS=1` targets the receipt's own block, so it should return instantly, but
`eth_blockNumber` was answered by a node that had not yet seen our block.

### Cost
| | tick 1 (first settle) | tick 2 (subsequent) |
|---|---|---|
| gasUsed | 134,217 | 75,029 |
| effectiveGasPrice | 6,000,000 wei | 6,000,000 wei |
| L2 execution fee | 805,302,000,000 wei | 450,174,000,000 wei |
| l1Fee (data availability) | 19,930,078,132 wei | 18,422,278,450 wei |
| L1 gas × price | 5,301 × 1,061,851,641 | 5,381 × 981,870,504 |
| **total** | **825,232,078,132 wei** | **468,596,278,450 wei** |
| L1 share of total | 2% | 4% |

**The first settlement on a channel costs ~1.8× a later one** (134,217 vs 75,029 gas): the first
write turns `paid` and `nonce` from zero to non-zero and funds the merchant account, all cold-slot
costs that later settlements do not repeat. The cost table in ch. 4 must not quote one figure for
"a settlement" — and M4's amortisation claim should be computed against the **75,029** steady-state
number, since 200 ticks settle as one *subsequent* transaction in a channel that is already open.

L1 share is only 2–4% here because the calldata is small (~5.3k L1 gas) and Base Sepolia's L1 gas
price was ~1 gwei. It is still recorded per run, because on a busier L1 it is the term that moves.

### Deviations to carry forward
- **Funder = gateway.** On anvil these were separate roles (vehicle owner's wallet vs onboard
  unit). One faucet drip has to cover both gas and the deposit, so `FUNDER_PRIVATE_KEY` is the
  gateway key here. Nothing H1 or H2 measures changes — the Pi still holds no ETH and sends no
  transaction — but the topology differs from the M2 row.
- **Anvil dev keys replaced.** The gateway and merchant were using anvil's well-known
  deterministic keys, which are swept by bots on public testnets. Fresh keys were generated for
  Base Sepolia; the anvil `.env` is preserved as `.env.anvil` so the M1/M2 local runs stay
  reproducible.
- **Merchant key was printed once** by `scripts/m2_setup.py` before that line was removed. It is
  testnet-only and holds ~0.0000079 ETH, but treat it as burned and rotate before any run whose
  output is published.
- **chrony still not running** on either box (Pi: systemd-timesyncd, laptop: w32time). Measured
  offset −9.0 ms, up from −4.5 ms at M2. Still invalidates nothing — no reported number is a
  cross-machine difference — but it is drifting, and should be fixed before M5.
- **Gateway balance remaining: 287,124,418,903,068 wei** (~0.000287 ETH) after deploy, open and
  two settlements. At ~469 Gwei-equivalent per steady-state settle that is ~600 more settlements,
  which is enough for M5's N≥30 per condition but not for a careless M4 loop.

### Reading this row
N=1. Instrumentation and topology proof on a real L2, not an H1 measurement. Tick 1's *latency*
numbers are not usable — they were taken before the confirmation-wait correction in bb61aea and
reported 3898.7 ms end-to-end with a nonsensical 2010 ms "network" term; its *cost* figures are
valid and are the first-settle column above. Tick 2 is the reference row.

## M3 cleanup — merchant key rotated, dedicated-ish RPC, chrony (2026-09-20)

Closing the three open items from the M3 row before M4. Not a new measurement
condition: same topology, same commit lineage, one tick run to verify the
changes took effect.

### 1. Merchant key rotated (burned key retired)
`scripts/m2_setup.py` printed the merchant private key to a terminal before that
line was removed, so the key is treated as compromised regardless of its value.

- burned: `0xE02981BB6C254CABFf6614c8d9Ea9D8F2dD91910`
- active: `0xc154F645c9f7308C5D5533Da97c97e615BA99C04`

**No redeploy was needed.** `PaymentChannel.open()` takes the merchant as an
argument and stores it per channel, so the signer is channel-scoped, not
contract-scoped — a new channel on the same contract carries the new merchant.
The contract at `0xd0D2D1680c17F1F11d246A80fc1E034c3d067766` is unchanged, which
also keeps the M3 explorer links valid.

| | old channel `0x0d8a46e9…70EC02` | new channel `0x387109a3…3beDbb` |
|---|---|---|
| merchant | burned key | rotated key |
| deposit | 200,000,000,000,000 wei | 100,000,000,000,000 wei |
| paid / nonce | 7,923,020,000,000 / 2 | 3,790,360,000,000 / 1 |
| status | retired, not used | **active** |

The burned key is kept in `.env` as `RETIRED_MERCHANT_PRIVATE_KEY_BURNED` rather
than deleted: it holds 7,923,020,000,000 wei of already-settled value, and it is
the record of which key countersigned the two M3 vouchers. It is not referenced
by any running component, and does not appear in any tracked file.

**192,076,980,000,000 wei is locked in the retired channel** (deposit minus paid).
Not lost — `close()` in M4 can refund it — but unavailable until then.

### 2. RPC: public pool → publicnode
The M3 row showed `t3-t2` = 1135 ms of gateway↔RPC round trips, not chain time.
Benchmarked the candidates on the four read calls the relayer makes before it can
broadcast, **with connection reuse** (web3's HTTPProvider keeps a `requests.Session`;
benchmarking with a fresh TLS handshake per call overstates cost ~2x and would have
picked a different winner):

| endpoint | median, 4 calls | per call |
|---|---|---|
| `sepolia.base.org` (was) | 679 ms | 169.8 ms |
| **`base-sepolia-rpc.publicnode.com`** (now) | **328 ms** | **82.0 ms** |
| `base-sepolia.drpc.org` | 1687 ms | 421.9 ms |

Effect on a real tick:

| span | M3 (`sepolia.base.org`) | after (`publicnode`) |
|---|---|---|
| gateway build + broadcast `t3-t2` | 1135.2 ms | **670.4 ms** |
| confirmation `t5-t4` | 1288.2 ms | **68.8 ms** |
| network + framing | 6.3 ms | 7.4 ms |
| signing `t1-t0` | 15.1 ms | 15.0 ms |

`t3-t2` fell 41%, and the confirmation wait collapsed 19x — that span was almost
entirely RPC-pool lag (`eth_blockNumber` answered by a node that had not yet seen
our block), which is exactly what the M3 row predicted.

**The reported `t4-t0` went 1337.9 → 1475.2 ms, which is not a regression.**
`t4-t3` (L2 inclusion) was 167.8 ms then and 769.2 ms now: the tick landed at a
different point in Base's 2 s block period. With N=1 that term is a uniform draw
over ~0–2 s and swamps a 465 ms improvement elsewhere. This is the same
block-cadence lottery flagged in the M1/M2 rows, and it is why only the
*component* spans are comparable at N=1.

**This is not yet a dedicated endpoint.** publicnode is still a shared pool, just
a faster one. A keyed Alchemy/Infura endpoint needs an account signup (captcha),
so it remains open; expect `t3-t2` to fall further when one is in place.

### 3. chrony
- **Pi:** chrony installed, active, enabled at boot, `systemd-timesyncd` yielded.
  Pinned via `/etc/chrony/conf.d/magis.conf` to `time.cloudflare.com` (anycast,
  reachable by name from both machines) with `0.europe.pool.ntp.org` as backup.
  Tracking: stratum 4, system time 0.68 ms slow, RMS offset 2.5 ms.
- **Laptop:** still `time.windows.com` — `w32tm /config` needs an elevated shell
  and this session is not elevated. Measured against the Pi's source anyway:
  `w32tm /stripchart /computer:time.cloudflare.com` gives −0.07, +0.41, −0.78,
  +1.60 ms over four samples, i.e. **already sub-2 ms from the Pi's reference**.

Application-level offset (gateway − device), from the paired (t_send,t2,t6,t4_dev)
estimator: **−4.5 ms (M2) → −9.0 ms (M3) → +2.7 ms (now)**. The drift is arrested.
Still a diagnostic only — no reported number is a cross-machine difference.

### Verification tick
`0x2c84e428ee8fb2e77aff8becad4b9a40d177e69b40d61dc364bcfbda4a37c731`, block
47069959, channel `0x387109a3…3beDbb`, nonce 1, gasUsed **134,229**.

That gas figure independently confirms the cold-slot finding in the M3 row: this
is a *first* settlement on a fresh channel and costs 134,229, against 134,217 for
the previous channel's first settlement and 75,029 for a subsequent one.

### Budget before M4
Gateway holds **185,540,217,548,292 wei** (~0.000186 ETH); a further ~288,286,620,000,000
wei sits locked across the two channels until `close()` lands.

**M4 as specified does not fit this budget.** 200 ticks at the current
`PRICE_WEI_PER_KWH` (140,000,000,000,000 wei/kWh, ~3.8e12 wei/tick) accumulate to
~7.6e14 wei, which exceeds both the gateway balance and any deposit it could fund.
Options, in order of preference: lower `PRICE_WEI_PER_KWH` for the M4 run (gas is
the reproducible figure; the EUR price is nominal anyway), shorten the tick, or
top up from the faucet. Needs a decision before M4 starts.

## M4 — the channel: 200 ticks, one on-chain settlement (Base Sepolia)
- Date: 2026-09-20
- Chain: Base Sepolia, chainId 84532, RPC `https://base-sepolia-rpc.publicnode.com`
- Commit: 70a41de (both machines)
- Contract (**redeployed** — `close()` and the `funder`/`closed` fields are new):
  [`0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9`](https://sepolia.basescan.org/address/0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9)
- Channel `0x8800F104092fAA7f5A0F0DF6aa47671Dad264685`, deposit 10,000,000,000,000 wei
- Sensor ticks originated on the Pi, as since M2. Meter seed 4, 50 kW, 2 s ticks.

### The result: 104.5x, 2.02 orders of magnitude
| | gas per micropayment |
|---|---|
| per-tick `settle()` (M3 steady state) | 75,029 |
| channel: `close()` / 200 | **718.0** |
| **reduction** | **104.5x (2.02 orders of magnitude)** |

**CLAUDE.md's M4 bar — "~2 orders of magnitude" — is met on the marginal figure.**

Including one-time channel setup, which is the fuller lifecycle question:

| | gas per micropayment |
|---|---|
| baseline: (open + 200 x settle) / 200 | 75,864.3 |
| channel: (open + close) / 200 | 1,553.3 |
| reduction | 48.8x (1.69 orders of magnitude) |

Both are reported because they answer different questions. The 104.5x is the
*marginal* cost of one more micropayment inside an open channel, which is what the
micropayment claim is actually about. The 48.8x amortises `open()` (167,067 gas)
over exactly 200 ticks; that term shrinks as a channel is used longer, so 48.8x is
a floor set by this run's length, not a property of the design. At 600 ticks the
same channel would show ~93x; the marginal figure does not move.

### Transactions
| step | tx | gasUsed |
|---|---|---|
| deploy (with `close()`) | [`0x4b41fc5d…7eac5e`](https://sepolia.basescan.org/tx/0x4b41fc5d9b09f867ff1ba0aa7d8a1b2d88ef8a8bb7aeea06cd01d771207eac5e) | 2,037,870 |
| `open()` | [`0x8bdeb59a…10d2ca6`](https://sepolia.basescan.org/tx/0x8bdeb59a938f36fce31221ee7d7c321714913ba2db05d9229654aa10c10d2ca6) | 167,067 |
| **`close()` — the only settlement** | [`0x7d4884a0…1a3e6dde`](https://sepolia.basescan.org/tx/0x7d4884a0d99aa7cbe67ee451b20347b451426ee6f1634cbc6b0b8ee81a3e6dde) | **143,590** |

`close()` emitted both `Settled(nonce=200, cumulative=7,776,822,200,000, delta=same)`
and `ChannelClosed(paidTotal=7,776,822,200,000, refunded=2,223,177,800,000)`.
Those sum to exactly the 10,000,000,000,000 wei deposit, and the contract's balance
for this channel is 0 — the escrow is conserved and fully drained.

`close()` (143,590) costs more than a subsequent `settle()` (75,029) and about the
same as a first settlement (134,229): it does the same cold-slot writes plus a second
value transfer for the refund. That is the number the amortisation divides, so the
comparison above is not flattered by using a cheaper transaction.

### Off-chain accumulation (the cost that moved, not vanished)
- 200 vouchers signed on the Pi, **0 on-chain transactions**
- total signing 2639.4 ms; mean 13.2 ms/tick, median 13.2 ms, slowest 14.8 ms
- wall time 2.65 s (not realtime-paced; see below)

"The micropayment became free" is only true on chain. Each tick still costs the Pi
~13.2 ms of CPU to sign — this is the term M7 must measure in joules, and the honest
claim is that per-micropayment cost moved off the chain and onto the device, where it
is ~5 orders of magnitude cheaper but not zero.

### Scaled price for this run — and why it changes nothing measured
`PRICE_WEI_PER_KWH` was set to **1,400,000,000,000 wei/kWh on the Pi for this run,
100x below the nominal 140,000,000,000,000** (0.35 EUR/kWh at 2500 EUR/ETH).

Purely a budget accommodation: 200 ticks at the nominal price accumulate ~7.8e14 wei
(~0.00078 ETH), more than the faucet-funded gateway holds, so no deposit it could fund
would cover the final voucher. At the scaled price the same 200 ticks accumulate
7,776,822,200,000 wei inside a 10,000,000,000,000 wei deposit.

**This does not touch what M4 measures.** Gas is a function of the calldata and the
storage writes, not of the amount transferred: `close()` costs 143,590 gas whether it
moves 7.8e12 or 7.8e14 wei. The gas column, the amortisation ratio and the 104.5x are
all identical at the nominal price. It is *not* a change to the protocol's economics
and the nominal price remains the default in `device/agent.py`.

### close() and H2
Closing is no weaker than spending: `close()` carries the same 3-of-3 signature
requirement as `settle()`, and the two share `_applyVoucher()` so a check can never
guard one and not the other. The refund goes to the recorded `funder`, never to
`msg.sender` — the gateway submits this transaction and pays its gas, and gains
nothing by doing so. Covered by 13 Foundry tests in `contracts/test/Close.t.sol`,
including a forged device signature, a wrong merchant signature, double-close,
settle-after-close, and closing one channel leaving another's escrow untouched.

**Stated limitation:** cooperative close only. There is no unilateral close with a
challenge window, so a counterparty who simply stops signing strands the funder's
remaining deposit. Production channels answer this with a challenge period during
which a higher-nonce voucher overrides a stale one. Out of scope for CLAUDE.md's M4
(open / accumulate / close) and documented in `PaymentChannel.sol` itself.

### Pacing
Ticks ran flat out (2.65 s) rather than paced at 2 s each (~6.7 min). `--realtime`
does the latter. Pacing changes neither the energy series (the meter integrates
`tick_seconds`, not wall time) nor any gas figure; it would only matter for a
wall-clock-duration claim, which M4 does not make.

### Budget after M4
Gateway holds **163,391,004,341,322 wei** (~0.000163 ETH). This run cost ~22.1e12 wei
of which 2,223,177,800,000 wei came back as the refund — the first time a channel has
returned anything, because `close()` did not exist before.

### Funds stranded in the earlier contract — cannot be recovered
`close()` required a contract change (`funder` and `closed` fields), so it is a **new
deployment**. The previous contract `0xd0D2D1680c17F1F11d246A80fc1E034c3d067766` has
no withdrawal path of any kind, and still holds **288,286,620,000,000 wei** (~0.000288
ETH) across its two channels. That is permanently locked: adding `close()` to a new
deployment cannot reach an old one, and the old contract has no `selfdestruct`, no
admin withdraw and no close.

This contradicts the expectation that implementing `close()` would recover it. It does
not, and no future milestone will — the ETH is gone for practical purposes. The lesson
for the thesis write-up is a real one about upgradeability: an escrow contract with no
exit path strands whatever is in it the moment its logic needs to change.

## M6 — security (H2): abuse suite + live attack (2026-09-20)
- Commit: (this commit)
- Foundry: 55 tests, 5 suites, 0 failed. `forge test` on commit below.
- Live: Base Sepolia, contract `0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9`,
  channel `0x387109a3C241D0722F96BB9ac8eefDa1aB3beDbb`.

### CLAUDE.md M6 checklist — coverage map
Audit first: M4's 13 `close()` tests covered **none** of the seven required cases for
`settle()` — they exercise the analogous cases on the exit path only, and
`test_closingOneChannelLeavesAnotherIntact` is escrow isolation, not signature replay.
All seven were written fresh.

| # | Required case | Test | Reverts with |
|---|---|---|---|
| 1 | Gateway-only signature | `GatewayAbuse::test_gatewayOnlySignatureReverts` | `bad device sig` |
| 2 | Forged device signature | `GatewayAbuse::test_forgedDeviceSignatureReverts` | `bad device sig` |
| 3 | Replayed voucher | `Replay::test_replayingTheSameVoucherReverts` | `not monotonic` |
| 4 | Non-monotonic amount | `GatewayAbuse::test_nonMonotonicAmountReverts` | `not monotonic` |
| 5 | Expired deadline | `GatewayAbuse::test_expiredDeadlineReverts` | `expired` |
| 6 | Voucher from another channel | `Replay::test_voucherFromAnotherChannelReverts` | `bad device sig` |
| 7 | Voucher from another chainId | `Replay::test_voucherSignedForAnotherChainIdReverts` | `bad device sig` |

Cases 6 and 7 are the EIP-712 domain doing its job: `channel` sits inside the signed
struct and `chainId`/`verifyingContract` inside the domain separator, so re-aiming a
voucher invalidates every signature over it. Both have a matching **positive control**
(`test_theSameVoucherIsValidForItsOwnChannel`, `test_theSameVoucherUnderThisChainIdSettles`)
so the reverts cannot be explained by the contract simply rejecting everything.

### Live attack (CLAUDE.md: "a live attempt from the running gateway")
`scripts/h2_live.py`. Two halves, because they answer different questions.

**Through the live gateway API** — what an honest gateway does. 3/3 refused, no
transaction: empty device signature (HTTP 422, `signature must be 65 bytes, got 0`),
gateway's own signature in the device slot (422, `bad device sig: signer is not the
channel's device`), 65 junk bytes (422, `signature is not recoverable`).

This proves little on its own and is reported as such: in the H2 threat model the
gateway *is* the adversary, and an adversary deletes its own checks.

**The gateway attacking the contract** — the question that matters. The script holds
the gateway key and nothing more, builds calldata through the gateway's production
path (`Relayer.build_settle_tx`), forges the device slot with its own key, and steps
over every off-chain guard including `estimate_gas`:

```
estimate_gas refused: execution reverted: bad device sig
  -> overriding the gas limit and submitting anyway.
forced tx      0x41b2dd32bee1ee17348f59f88ccb2d50ca7cb1b1ee1aceb21dead94af493bffa
mined in block 47070886, status 0, gasUsed 39,388
```

Mined and **reverted on-chain**: `status = 0`, revert reason `bad device sig`. Escrow
100,000,000,000 wei before and after; merchant balance 11,567,182,200,000 wei before
and after; channel `paid` still 0. The attack cost the gateway 236,328,000,000 wei in
burnt gas and bought nothing.

**4/4 live attacks blocked.** This is the H2 evidence: the boundary is enforced by the
chain, not by the gateway's good manners.

### Incidental finding: channel IDs are not unique across deployments
`open()` derives the id as `keccak256(device, gateway, merchant, _channelIndex)` — no
contract address, no chainId. Two deployments with the same participant triple
therefore mint **identical channel ids**. Observed live: channel
`0x387109a3C241D0722F96BB9ac8eefDa1aB3beDbb` exists on *both* the M3 contract
(`0xd0D2D168…`, deposit 100,000,000,000,000 wei, paid 3,790,360,000,000) and the M4
contract (`0xb746530c…`, deposit 100,000,000,000 wei, paid 0).

Not a vulnerability — storage is per-contract and the EIP-712 domain binds
`verifyingContract`, which `Replay::test_voucherSignedForAnotherDeploymentReverts`
demonstrates. But it has a direct consequence for M5: **the unique key for a run is
(contract, channel), not channel alone.** Keying the CSV on channel would silently
merge rows from two deployments.

### Full `forge test` output for ch. 4
See the table below; regenerate with `forge test -vv` from `contracts/`.

## M5 setup — Pi WiFi link brought up (2026-10-14)
Not a measurement. Records the network configuration the M5 WiFi condition runs on,
because it is part of the experimental setup and was changed to make the condition
possible at all.

### What was wrong
The Pi's `wlan0` (`D8:3A:DD:1A:23:26`, Broadcom, brcmfmac) could not join the lab
router's network `5G_Gateway_9382C2` on either radio. Every attempt ended in
`Authentication with <bssid> timed out` — the AP never answered the 802.11
Authentication frame. No `ASSOC-REJECT`, no status code, no 4-way-handshake failure.

### Diagnosis, in order
1. **MAC ACL suspected, ruled out.** The router (ZTE 5G CPE) was factory-reset, which
   clears any access control list. The failure reproduced unchanged afterwards. The
   earlier hypothesis that a MAC filter was responsible was wrong.
2. **Pi radio ruled out.** The same `wlan0` joined a phone hotspot (WPA2-PSK, 2.4 GHz)
   on the first attempt: associated, 4-way handshake complete, DHCP lease.
3. **Cause: the router's WPA2/WPA3 transition mode.** Both BSSIDs advertised
   `WPA2 WPA3` with RSN AKMs `psk sae`. Setting the router to **WPA2-PSK (AES), PMF off**
   fixed it immediately; the Pi associated to the 5 GHz BSSID on the next attempt.
   The Pi's profile was already pinned to `wpa-psk`/`rsn`/`ccmp`, so the incompatibility
   was in how the AP handled a WPA2-only client in transition mode, not in the client.

### Configuration as of this entry
| | |
|---|---|
| Router | ZTE 5G CPE, LAN `192.168.32.1`, factory-reset 2026-10-14 |
| Router security | **WPA2-PSK, AES, PMF off** (both radios) — changed from WPA2/WPA3 default |
| SSID | `5G_Gateway_9382C2` — 2.4 GHz BSSID `B8:D4:BC:93:82:C2` (ch 11), 5 GHz BSSID `B8:D4:BC:95:82:C2` (ch 36) |
| Pi WiFi profile | `netplan-wlan0-5G_Gateway_9382C2`: `wpa-psk`, `rsn`, `ccmp`, PMF disabled, **band locked to 5 GHz (`a`)**, permanent MAC |
| Pi `eth0` | `192.168.32.63`, route metric 100 |
| Pi `wlan0` | `192.168.32.64`, route metric 600 |
| Laptop (gateway) | `192.168.32.54`, **wired Ethernet** — so the WiFi condition varies only the Pi's hop |

5 GHz was chosen over 2.4 GHz deliberately: 2.4 GHz channels 1/3/6/9/11 all carry
neighbouring networks (`Cgates-*`, `RUT_6A74_2G`, `Internetelis`, `TP-LINK1`, …), while
5 GHz ch 36 is nearly clear. Pinning the band stops the Pi roaming between radios
mid-run, which would add a second, unrecorded variable to the condition.

Link sanity, 5 pings Pi → router: `eth0` avg 0.74 ms, `wlan0` avg 3.65 ms (max 7.9 ms),
0% loss on both.

### Consequence for the runner
With both links up the kernel routes everything over `eth0` (metric 100 < 600), so a
"WiFi" run with the cable still connected would silently be an Ethernet run. Each
condition must take the other interface down, and each CSV row must record the
interface the traffic actually left by, not the one the condition intended.

## M5 — Base Sepolia (L2), Ethernet and WiFi, N=30 each (2026-10-14)
- Chain: Base Sepolia, chainId 84532, RPC `https://base-sepolia-rpc.publicnode.com`
- Commit: **02b8bb5** on both machines (recorded per row as `commit` / `piCommit`)
- Contract `0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9`, channel
  `0x69af732caC97151F7bE06C2DeF0E84F222D420D2` (opened for M5:
  [`0xd45879cc…6a36a`](https://sepolia.basescan.org/tx/0xd45879cca24a9aae690803e60209aa6157137085c7cf74945c8899206296a36a),
  149,967 gas, deposit 0.00001 ETH). Nonces 1–6 were smoke runs, not in the dataset.
- Runner: `experiments/runner.py`, gap uniform 2–4 s, other interface taken down per condition,
  route checked before every tick. Network setup as in the "M5 setup" entry above.
- Data: `experiments/results/m5_base-sepolia_eth_20261014T145732Z-251679.csv`,
  `experiments/results/m5_base-sepolia_wifi_20261014T150030Z-880a87.csv`
- **Pi config, as-is (defaults):** WiFi power save **on** (NM `powersave=default`, brcmfmac default);
  CPU governor **`ondemand`**, 600–1800 MHz. Both shape the numbers below — see "Reading this row".

### Results (60/60 ok, 0 failed, 0 reverted)
| | Ethernet mean ± 95% CI (median) | WiFi mean ± 95% CI (median) |
|---|---|---|
| **reported `t4-t0`** | **1041.9 ± 66.0 ms** (1005.6) | **1173.2 ± 100.3 ms** (1102.8) |
| signing `t1-t0` | 34.1 ± 3.5 ms (38.9) | 30.8 ± 4.4 ms (38.6) |
| network, both legs | 7.4 ± 0.7 ms (7.3) | 145.7 ± 67.6 ms (17.8) |
| gateway build + broadcast `t3-t2` | 735.9 ± 45.8 ms | 741.4 ± 37.5 ms |
| L2 inclusion `t4-t3` | 233.9 ± 47.1 ms | 225.5 ± 57.4 ms |
| confirmation `t5-t4` (not in reported) | 1572.0 ± 184.9 ms | 1428.4 ± 199.7 ms |
| clock offset (diagnostic) | +2.1 ms | −63.0 ms (median +0.4) |
| gasUsed | 77,278 | 77,290 |
| total fee (L2 exec + l1Fee) | 4.66e11 wei | 4.64e11 wei |

Welch t-test, latency eth vs wifi: t = −2.24, p = 0.030. Network term: t = −4.19, p = 0.0002.

### Reading this row
- **H1 latency: ~1.0–1.2 s end-to-end on L2**, "low seconds" as hypothesised. The biggest
  component is not the chain: `t3-t2` (gateway ↔ public RPC round trips) is ~740 ms, inclusion
  only ~230 ms. A keyed RPC endpoint remains the highest-leverage improvement (open since M3).
- **WiFi network term is bimodal.** 19/30 runs at 10–18 ms; 11/30 at 187–518 ms. In each slow run
  the offset estimate ≈ −½ × network, i.e. the whole excess is on the gateway→Pi leg: the AP
  buffering the reply for a dozing radio. This is WiFi power save, not link quality. The eth/wifi
  latency difference (~130 ms) is almost entirely this effect.
- **Signing ~39 ms median, vs 13.2 ms in M4.** M4 signed back-to-back with the CPU already
  clocked up; here 2–4 s idle gaps let `ondemand` drop to 600 MHz first. The same 13 ms appears
  in runs that caught a high clock. Not a regression — a governor effect, and an M7 confound.
- **l1Fee ≈ 100–3000 wei**, vs ~1.8e10 wei at M3. Base Sepolia's L1 data cost has collapsed
  since September; the L1 share of the fee is now ~0%. Recorded as observed, stated in ch. 4.
- **gasUsed ≈ 77,280** per settle on this channel, vs 75,029 at M3. Small, stable (sd ~10);
  to be stated, not silently compared.
- **`t5-t4` ≈ 1.5 s again** with `CONFIRMATIONS=1` (was 69 ms after the M3 RPC switch):
  publicnode's pool lag is back. Excluded from the reported number by construction.

### Budget after
Gateway holds **120,341,615,040,646 wei** (~0.000120 ETH) after 66 settles, one open and the 0.00001 ETH deposit.

## M5 controlled config — WiFi power save off (2026-10-14)
`netplan-wlan0-5G_Gateway_9382C2`: `802-11-wireless.powersave` `default` → **`2` (disable)**.
Verified with laptop→Pi pings over `wlan0`, 3 s apart (the idle pattern the runner produces):

| powersave | 10 pings, ms |
|---|---|
| default (on) | 16, 7, 5, 6, 5, **447, 507, 505**, 7, **479** |
| disable | 5, 6, 6, 5, 7, 7, 5, 6, 6, 5 |

The 450–510 ms tail on 4/10 pings matches the slow-run cluster in the first M5 WiFi session, so
the attribution there is confirmed. From this commit the runner records `wifiPowersave` and
`cpuGovernor` in every row.

## M5 — Base Sepolia, controlled Pi config, Ethernet and WiFi, N=30 each (2026-10-14)
- Commit **23ca4a2** both machines. Same chain, contract, channel and runner settings as the
  default-config pair above (channel nonces 67–126).
- Pi config: WiFi powersave **disable**, CPU governor **performance** (all 4 cores, 1.8 GHz).
  The governor was set by hand (`sysfs`, root) and does **not** survive a reboot; each row's
  `cpuGovernor` column records what was actually in force.
- Data: `m5_base-sepolia_eth_20261014T160935Z-dbbbcc.csv`, `m5_base-sepolia_wifi_20261014T161224Z-0ef90b.csv`
- 60/60 ok.

### Default vs controlled (mean ± 95% CI)
| | eth default | eth controlled | wifi default | wifi controlled |
|---|---|---|---|---|
| **reported `t4-t0`** | 1041.9 ± 66.0 | **957.5 ± 54.5** | 1173.2 ± 100.3 | **984.6 ± 67.0** |
| signing `t1-t0` | 34.1 ± 3.5 | **13.6 ± 0.1** | 30.8 ± 4.3 | **13.5 ± 0.1** |
| network, both legs | 7.4 ± 0.7 | 6.1 ± 0.4 | 145.7 ± 67.5 | **13.5 ± 0.7** |
| runs with network > 100 ms | 0 | 0 | 11 | **0** |
| build + broadcast `t3-t2` | 735.9 | 709.7 | 741.3 | 704.1 |
| L2 inclusion `t4-t3` | 233.9 | 214.7 | 225.4 | 240.4 |

All in ms. gasUsed 77,290, total fee ≈ 4.65e11 wei per settle (unchanged by config, as expected).

### Reading this row
- **Both confounds removed.** Signing collapses to 13.5 ms with a CI of ±0.1 ms — the M4
  back-to-back figure — confirming the governor attribution. The WiFi slow cluster is gone
  (0/30 runs over 100 ms, down from 11/30), confirming power save.
- **Controlled, WiFi costs ~7 ms more than Ethernet on the wire** (13.5 vs 6.1 ms; Welch
  p ≈ 2e-22), but that is invisible end-to-end: latency eth vs wifi p = 0.52. At L2 block
  cadence and public-RPC overhead, the device's link choice is not what limits latency.
- **The default-config WiFi penalty (~190 ms) was almost entirely power save,** not the radio
  link. That is a device-configuration finding for ch. 4: an IoT agent left with stock power
  management pays it on every reply, and disabling power save costs energy (an M7 question).
- **Where the second goes, controlled:** ~70% gateway↔RPC round trips (`t3-t2` ≈ 705 ms), ~23%
  L2 inclusion (≈ 215–240 ms, half a block period on average as expected — **wrong, corrected
  2026-10-15 below: on Base this is a Flashblocks pre-confirmation, not block inclusion**), ~2% signing, ~1%
  network. The chain is not the bottleneck; the public RPC endpoint is.
- Kurt et al. (2021) WiFi reference: 2.6 s. Ours: 0.98 s on WiFi with on-chain settlement per tick.

### Budget after
Gateway holds **92,463,517,804,653 wei** (~0.000092 ETH) after 126 settles on this channel.

## M5 — L1 baseline: Ethereum Sepolia, controlled Pi config, Ethernet and WiFi, N=30 each (2026-10-14)
- Chain: **Ethereum Sepolia, chainId 11155111**, RPC `https://ethereum-sepolia-rpc.publicnode.com`
  (client reth/v2.7.0). Gateway env `.env.sepolia`; Pi overlay `~/magis/.env.sepolia`.
- Commit **c9b0329** both machines. Pi config controlled (powersave disable, governor performance).
- Funding: 0.05 ETH from the Google Cloud Sepolia faucet to the gateway `0xc2084f9f…B324`.
- Contract `0xd0D2D1680c17F1F11d246A80fc1E034c3d067766`
  ([deploy `0x90b9a838…a973f`](https://sepolia.etherscan.io/tx/0x90b9a83829449730ab329bfa88d36eb2041913c8151f4ea2e07d16ad093a973f)),
  channel `0x8800F104092fAA7f5A0F0DF6aa47671Dad264685`
  ([open `0x0d1dd6a5…eed9`](https://sepolia.etherscan.io/tx/0x0d1dd6a5ba7506e88aa43dcbdf5899061525ae7ecfc06817992a345febcdeed9)),
  deposit 0.00001 ETH. Nonces 1–2 smoke, 3–62 dataset.
- **Address collision, not a mix-up:** the Sepolia contract has the same address as the retired M3
  contract on Base Sepolia, and the channel id equals the closed M4 Base channel. Both follow from the
  same deployer key at the same account nonce (and the M6 finding that channel ids omit the contract).
  Every row carries `chainId` and `contract`; never key on address alone.
- Gap 12–24 s (≥ one 12 s slot). Data: `m5_sepolia_eth_20261014T163602Z-960d1c.csv`,
  `m5_sepolia_wifi_20261014T164908Z-4086b4.csv`. **60/60 ok.**

### Same build, much higher gas for state creation
Creation bytecode is byte-identical to the Base deployment (verified on-chain); the runtime code
differs only in three short runs holding the EIP-712 immutables (cached chainId and
`address(this)`). The gas is not:

| | Base Sepolia (L2) | Ethereum Sepolia (L1) | ratio |
|---|---|---|---|
| deploy | 2,037,870 | **14,375,662** | 7.05x |
| `open()` | 167,067 (M4) / 149,967 (M5) | **694,887** | ~4.2x |
| first `settle()` on a channel | 111,477 | **467,793** | 4.2x |
| subsequent `settle()` | 77,290 | **88,365** | 1.14x |

The pattern — large multipliers exactly where new state is created (code deposit, fresh storage
slots), small where existing slots are updated — is consistent with Ethereum Sepolia running a
**state-creation gas repricing that Base Sepolia has not adopted**. *Which* upgrade/EIP must be
confirmed from the Sepolia fork schedule before ch. 4 names it. Consequence for H1: "gas units are
reproducible" holds per chain, but the **same contract no longer costs the same gas units on L1 and
L2**, so the cost table must state gas per chain.

### Results, controlled config (mean ± 95% CI, ms)
| | L2 Base eth | L2 Base wifi | **L1 Eth eth** | **L1 Eth wifi** |
|---|---|---|---|---|
| **reported `t4-t0`** | 957.5 ± 54.5 | 984.6 ± 67.0 | **8169.9 ± 1454.7** | **8736.4 ± 1354.8** |
| median | 981.5 | 984.6 | 8400.3 | 8695.5 |
| signing | 13.6 | 13.5 | 13.6 | 13.5 |
| network, both legs | 6.1 | 13.5 | 8.5 | 18.3 |
| build + broadcast `t3-t2` | 709.7 | 704.1 | 676.6 | 682.4 |
| block inclusion `t4-t3` | 214.7 | 240.4 | **7458.0** | **8009.0** |
| gasUsed (settle) | 77,290 | 77,290 | 88,360 | 88,378 |
| effectiveGasPrice | ~6.0e6 wei | ~6.0e6 wei | ~1.0e6 wei | ~1.0e6 wei |

L1 − L2 latency: **+7.2 s** (eth, p = 4.7e-11), **+7.8 s** (wifi, p = 1.6e-12). The whole difference
is block inclusion; build + broadcast does not differ (p = 0.11 / 0.19). WiFi vs Ethernet on L1:
p = 0.56 — as on L2, the device's link is invisible end-to-end.

### Inclusion verified against block timestamps
For all 60 L1 rows, broadcast (`t3`) → block timestamp is 0.8–13.4 s (mean 6.5 s, ~half a slot) and
**every transaction landed in the next block** — none waited an extra slot at 0.001 gwei. Block
timestamp → receipt seen (`t4`) is 1.2 s mean (max 3.5 s): propagation + RPC lag, inside `t4-t3`.
So the ~8 s is the slot time, not RPC slowness.

### Reading this row (H1)
- **Latency:** L2 settles ~8.5x faster (≈1.0 s vs ≈8.2–8.7 s). On L2 the public RPC round trips
  dominate (~70%); on L1 the block slot dominates (~90%). Kurt et al. (2021) WiFi 2.6 s sits between.
- **Cost: testnet prices do not show the L1/L2 gap and must not be used for it.** Sepolia gas was
  ~0.001 gwei, Base Sepolia ~0.006 gwei — on testnets L1 *looks* cheaper. The cost comparison must be
  gas units per chain (table above) × mainnet gas prices pinned to one stated date, plus Base's L1
  data fee. Not done yet — needs the reference date chosen.
- Network term is ~2–5 ms higher in the L1 sessions than the L2 controlled sessions on the same
  links (eth 8.5 vs 6.1, wifi 18.3 vs 13.5). Same config, ~30 min later; ambient LAN/RF load is the
  plausible cause. Small against an 8 s total, noted so it is not mistaken for a chain effect.

### Budget after
Sepolia gateway: **49,969,070,816,102,527 wei** (~0.04997 ETH). The whole L1 baseline — deploy, open,
deposit, 62 settles — cost ~3.1e13 wei at testnet prices.

## H1 cost table — mainnet prices, reference date 2026-10-14
- Script: `experiments/costs.py --date 2026-10-14`; outputs `experiments/analysis/costs_2026-10-14.{csv,json}`.
- **Read-only mainnet access** (approved 2026-10-14): `eth_simulateV1`, `eth_feeHistory`, `eth_call`.
  No mainnet key, no funds, nothing broadcast. RPCs: Ethereum `ethereum-rpc.publicnode.com`,
  Base `mainnet.base.org` (publicnode's Base endpoint refuses history without a token).
- Gas price: per block, base fee + median priority fee, 24 h before the run — Ethereum 7,201 blocks
  to #26192178, Base 24 × 1,024-block windows to #52604441. ETH/EUR: CoinGecko daily, 2,228.86.

### Gas units by simulation, validated against real transactions
Ethereum Sepolia's repricing (fresh SSTORE 126k vs 43k; code deposit ~7x) is **not on mainnet**:
Ethereum mainnet, Base mainnet and Base Sepolia charge identical gas for the probes and for the full
lifecycle. So Sepolia's measured gas cannot stand in for mainnet L1. Gas units below come from
`eth_simulateV1` of the whole lifecycle on each chain (throwaway keys, EIP-712 signed for that
chainId, one contract, three channels). Controls — simulation vs the real testnet transactions:

| control | simulated | measured | diff |
|---|---|---|---|
| Base Sepolia deploy / open first / open later | 2,037,870 / 167,067 / 149,967 | same | 0 / 0 / 0 |
| Base Sepolia settle first / settle / close-only | 111,441 / 77,229 / 143,578 | 111,477 / 77,290 / 143,590 | −36 / −61 / −12 |
| Eth Sepolia deploy / open first | 14,375,662 / 694,875 | 14,375,662 / 694,887 | 0 / −12 |
| Eth Sepolia settle first (new merchant) / settle | 467,757 / 88,329 | 467,793 / 88,365 | −36 / −36 |

All within 61 gas (calldata zero-byte noise from random signatures). Scenario matters and is
explicit: `open` later vs first channel differs by 17,100 (`_channelIndex` 0→1); a first settle paying
a never-funded merchant costs +25k on mainnet, +183k on Sepolia.

### Mainnet prices, 24 h
| | median | p10 | p90 |
|---|---|---|---|
| Ethereum gas price | 0.1163 gwei | 0.0670 | 0.8216 |
| Base gas price | 0.0060 gwei | 0.0060 | 0.0065 |
| Base L1 data fee, one settle (760 B signed) | 2.77e9 wei | 2.33e9 | 1.51e10 |

### The table (EUR at 2,228.86 EUR/ETH; median [p10–p90])
| operation | gas (both chains) | Ethereum L1 | Base L2 (exec + L1 data) |
|---|---|---|---|
| settle, per payment | 77,229 / 77,217 | **€0.0200** [0.0115–0.1414] | **€0.00104** [0.00104–0.00115] |
| settle, first on channel | 111,441 | €0.0289 | €0.00150 |
| open (later channel) | 149,967 | €0.0389 | €0.00201 |
| close (only settlement, M4) | 143,566 | €0.0372 | €0.00193 |
| deploy (one-off) | 2,037,870 | €0.528 | €0.0273 |
| **per tick, channel, close/200** | 717.8 | €0.000186 | **€0.0000097** |
| per tick, channel, (open+close)/200 | 1,467.7 | €0.000381 | €0.0000197 |

### Reading this (H1 cost)
- **Per settlement, L2 is ~19x cheaper than L1 at the median price** (€0.00104 vs €0.0200), and ~120x
  at the day's p90 (€0.00115 vs €0.141): Ethereum's fee is volatile, Base's barely moves.
  "Far below L1" holds, but the median gap is ~1.3 orders of magnitude, not more — Ethereum mainnet
  gas was cheap on this date (0.12 gwei). State the date; the ratio moves with L1 congestion.
- **The channel matters more than the chain.** 200 ticks per `close()` cuts per-payment cost ~108x
  on either chain. Channel on L2 vs per-tick settle on L1: **€0.0000097 vs €0.0200, ~2,000x.**
- **Base's L1 data fee is now negligible:** 2.8e9 wei of ~4.7e11 per settle, ~0.6%. CLAUDE.md's warning
  that forgetting `l1Fee` "understates rollup cost by a lot" was true before blob data (EIP-4844); at
  these blob prices it is not. Still measured and reported, because it is the term that would move
  if blob demand rose (its own p90 is 5.5x its median).
- Gas units are identical on both mainnets for this contract, so **the whole L1/L2 cost difference is
  price, not gas**. On testnets it was the reverse (Sepolia's repricing changed the gas, the prices
  were meaningless) — which is exactly why testnet cost figures are not used for H1.

### Identified: Ethereum Sepolia runs Glamsterdam (EIP-8037), mainnet does not (checked 2026-10-14)
The state-creation repricing seen on Ethereum Sepolia is the **Glamsterdam** network upgrade, active on
Sepolia since **2026-10-06 13:53:36 UTC** (epoch 353,024; Ethereum Foundation testnet announcement,
2026-09-17). Our Sepolia RPC reports reth/v2.7.0, the Glamsterdam-ready release. Mainnet and Hoodi
activation dates were **not set** at the announcement. All M5 L1 runs (2026-10-14) were post-fork.

The operative EIP is **EIP-8037, State Creation Gas Cost Increase** (status *Last Call*, deadline
2026-11-01, so parameters may still change), with cost per state byte CPSB = 1,530 gas. Checked against
our own numbers:

| | EIP-8037 spec | measured / simulated here |
|---|---|---|
| new account (value to empty account) | 25,000 → 120 × 1,530 = **183,600** | first settle to never-paid merchant, Sepolia − no-surcharge case: **183,588** (mainnet: 24,976) |
| code deposit | 200 → **1,530** gas/byte, + `GAS_CREATE` 32,000 → 183,600, + hash 6/word | deploy (9,159 B runtime) Sepolia − mainnet: **+12,337,792**; spec predicts ≈ +12,335,000 |
| new storage slot | 20,000 → 64 × 1,530 = **97,920** | 1-slot probe: +82,623 vs mainnet (= +77,920 from 8037, rest from the same fork's access/intrinsic changes, EIP-8038/EIP-2780 — not final) |

The same fork also carries EIP-2780 (intrinsic gas), EIP-7976 (calldata floor) and EIP-8038 (state-access
costs), which plausibly account for the remaining ~+11k on a recurring `settle()` (88,329 vs 77,229),
where no new state is created. Not separated further here.

**Consequence for the H1 cost table:** it prices **mainnet as it was on 2026-10-14, pre-Glamsterdam.**
When Glamsterdam reaches mainnet, Ethereum L1's one-off and state-creating operations get much dearer
(deploy ~7x, `open()` ~4x, first settle to a new payee +183.6k gas), while the recurring per-payment
`settle()` rises ~14%. That only widens the L1 cost gap the table already shows; Base adopts L1 forks on
its own OP-stack schedule. Ch. 4 should cite the table as pre-Glamsterdam and name this as a threat to
validity with a known direction.

## M5 + M7 fallback — device CPU time, Base Sepolia, WiFi, controlled, N=30 (2026-10-15)
- Commit **c602b61** both machines (adds per-run CPU time to `device/run_batch.py`).
  Same contract `0xb746…4bF9`, channel `0x69af…20D2`, nonces 129–158. Runner defaults (gap 2–4 s).
- Pi config, per row: WiFi powersave **disable**, governor **performance** (re-set by hand after a
  reboot; verified 4/4 cores before the session), `iface` wlan0 in all rows.
- Data: `m5_base-sepolia_wifi_20261015T145753Z-5c1e14.csv` — **30/30 ok**, 0 runs with network > 100 ms.
- Why: no USB power meter, so M7 falls back to CPU time as the device-cost figure — **a proxy for
  energy, stated as a limitation, not an energy measurement.**

### Device CPU time per payment (mean ± 95% CI, n = 30, ms)
| | mean ± CI | median | min | max |
|---|---|---|---|---|
| `cpu_sign_ms` — tick + voucher build + EIP-712 hash + sign | **13.50 ± 0.13** | 13.46 | 13.21 | 15.10 |
| `cpu_device_ms` — whole device-side operation, excl. merchant | **16.17 ± 0.16** | 16.10 | 15.87 | 18.31 |
| `cpu_countersign_ms` — merchant signature (simulated on the Pi) | 13.18 ± 0.06 | 13.18 | 12.91 | 13.56 |

Clock: `CLOCK_PROCESS_CPUTIME_ID` via `time.process_time_ns()` (user + system, all threads).

### Reading this row
- **Signing is CPU-bound and is most of the device's work.** CPU time for signing equals its wall
  time (median ratio 1.003 vs `signing_ms`), and is 83% of the device's CPU per payment. The rest —
  request building, JSON, the HTTP exchange — is ~2.7 ms (median). The ~1 s the device spends
  waiting for the gateway's receipt costs it effectively no CPU: the chain work sits on the gateway.
- **The merchant's signature costs the same as the device's** (13.2 vs 13.5 ms); in this prototype it
  runs on the Pi, so the Pi's actual CPU per payment is ~29.3 ms. Reported separately because in a
  deployment it is the charging station's work.
- **What this does not count:** kernel network work in softirq context (WiFi driver), the radio's
  own power, idle/baseline draw, the one-off keystore decryption at batch start. A lower bound on
  device effort, not joules. No CPU-time→energy conversion is made here (no measured power figure).

### Latency in this session, and pooling
Latency 948.3 ms mean (sd 195.4) vs 984.6 in the 2026-10-14 WiFi controlled session: Welch p = 0.46
(signing p = 0.70, network p = 0.10). Same condition, so `analyze.py` pools both sessions:
**L2 WiFi controlled is now n = 60: 966.5 ± 48.3 ms** (median 935.1). Knock-on in `tests.csv`:
eth vs wifi latency p = 0.80 (was 0.52); wire penalty 6.9 ms, p = 3.6e-32; signing eth vs wifi
p = 0.11 (was 0.025 — that small difference does not hold up); L1 − L2 on WiFi +7.8 s, p = 1.5e-12.

### Clock note
Per-session mean clock-offset diagnostic **+487.6 ms** (previous sessions +2.1 to +7.3 ms). Cause:
the **laptop**, not the Pi — Pi chrony locked to time.cloudflare.com (system time 7 µs off), laptop
w32time last synced ~4 h earlier and measured **−0.48 s** against time.cloudflare.com right after
the session (`w32tm /stripchart`). No reported number crosses machines (latency is device-monotonic
minus a gateway-internal span), so latency, signing, network and CPU figures are unaffected; only the
offset diagnostic moved. Before the next session: `w32tm /resync` from an elevated shell.

### Budget after
Gateway holds **77,624,533,793,983 wei** (~0.000078 ETH) on Base Sepolia.

## Correction — Base `t4` is a Flashblocks pre-confirmation, not a sealed block (2026-10-15)
Found while designing the H2 throughput run. The note above ("L2 inclusion ≈ 215–240 ms, half a
block period") cannot be right: half of Base's 2 s block period is 1 s, not 230 ms.

**Check:** each run's `t4` (receipt received) against the timestamp of the block its receipt names,
all M5 sessions (`eth_getBlockByNumber`, Base Sepolia and Ethereum Sepolia publicnode):

| chain | `t4` − block timestamp (median per session) | runs with `t4` before the block's timestamp |
|---|---|---|
| Base Sepolia (5 sessions) | −1.55, −1.28, −1.04, −0.88, −0.82 s | 100%, 100%, 100%, 100%, 90% |
| Ethereum Sepolia (2 sessions) | +0.84, +0.96 s | 0%, 0% |

On Base the gateway holds a receipt 0.8–1.5 s before the block containing the transaction is
sealed. That is Base **Flashblocks**: the sequencer streams 200 ms sub-blocks, and Flashblocks-aware
RPC nodes return receipts for pre-confirmed transactions. Base Sepolia has Flashblocks and Base's
public endpoints are Flashblocks-enabled (Base docs; QuickNode, GetBlock docs). (The 2026-10-15
session's smaller lead is partly the laptop clock being ~0.48 s off, see the M7 entry.) `t5`
(1 confirmation: `eth_blockNumber` ≥ the receipt's block, polled every 200 ms) lands 0.2–0.7 s after
the block timestamp — that is the sealed block. On L1 `t4` and `t5` coincide (~0.1 s apart).

**Consequences.**
- On Base, reported latency `t4 − t0` is **time to sequencer pre-confirmation**, and `t4 − t3` is
  pre-confirmation wait, not block inclusion. The relayer's docstring ("CONFIRMATIONS=1 stamps t5
  immediately and t5 − t4 is ~0") holds on L1 and not on Base.
- `analyze.py` now also reports **`sealed_ms` = latency + (t5 − t4)**, time to the sealed block
  (still one device span + one gateway span, no cross-machine clock). Controlled config:

| | L2 eth | L2 wifi (n=60) | L1 eth | L1 wifi |
|---|---|---|---|---|
| to pre-confirmation (`t4`) | 957.5 ± 54.5 | 966.5 ± 48.3 | — | — |
| to sealed block (`t5`) | **2292.7 ± 228.3** | **2419.4 ± 168.4** | 8256.4 ± 1455.0 | 8825.0 ± 1354.9 |

  L1 − L2 to a sealed block: +6.0 s (eth, p = 2.7e-09), +6.4 s (wifi, p = 1.2e-10): L1 is ~3.6×
  slower to a sealed block, vs ~8.5× when L2 is counted to pre-confirmation.
- **H1 holds on either definition** (both L2 figures are low seconds). The thesis must say which it
  reports, and present both. Neither is finality: a Base block is final once its batch is posted and
  finalised on L1 (minutes), an Ethereum block after two epochs (~13 min). Finality was not measured.
- No raw data changes; only the interpretation of `t4` on Base, and the added `sealed_ms`.

## H2 throughput — 3-of-3 vs single-signature baseline (2026-10-15)
- Code: commit **e831b13** (`experiments/throughput.py`, test-only baseline
  `contracts/test/baseline/SingleSigChannel.sol` = `PaymentChannel` with the device signature as
  the only check: a classic unidirectional channel). Outputs: `experiments/analysis/throughput.json`,
  `throughput_onchain.csv`, `throughput_gateway.csv`.
- "Without destroying throughput" is measured as the difference between the two contracts, three ways.

### 1. On chain (eth_simulateV1, read-only; prices = cost table 2026-10-14)
Controls: simulated 3-of-3 later settle 77,217 vs 77,290 real (Base Sepolia), 88,333 vs 88,365 real
(Ethereum Sepolia) — both ok.

| per later `settle()` | single-sig | 3-of-3 | difference |
|---|---|---|---|
| gas (Ethereum mainnet / Base mainnet) | 62,929 / 62,925 | 77,233 / 77,229 | **+14,304 (+22.7%)** |
| calldata | 324 B | 644 B | +320 B (2 × [offset + length + 65 B padded to 96]) |
| Base L1 data fee (median of 25 paired blocks) | 1.95e9 wei | 2.92e9 wei | +50% |
| EUR, Ethereum mainnet | €0.016316 | €0.020025 | +22.7% |
| EUR, Base mainnet | €0.000846 | €0.001039 | +22.9% |
| settles per block (gas limit 60M / 400M) | 953 / 6,356 | 776 / 5,179 | **−18.5%** |

The 3-of-3 settle euro figures reproduce the cost table (€0.0200 / €0.00104). Settles per block is
a ceiling — a whole block for this contract — and matters as a ratio: the 3-of-3 costs ~19% of the
chain's capacity for this operation. First settle on a channel (Ethereum mainnet): 97,129 → 111,429 gas (the same +14,300).

### 2. Gateway work per voucher (laptop, one core, N = 1000, perf_counter_ns)
| step | ms, mean ± 95% CI |
|---|---|
| verify device signature | 6.36 ± 0.06 |
| verify merchant signature | 6.43 ± 0.06 |
| co-sign (gateway) | 5.22 ± 0.06 |
| encode settle, 3 sigs / 1 sig | 0.99 / 0.72 |
| **path, 3-of-3 / single-sig** | **19.00 ± 0.15 / 7.07 ± 0.07** |

→ one core processes **53 vouchers/s** under 3-of-3 vs 141/s single-sig (2.7×). Python
(eth-account, pure-Python keccak/ECDSA paths) on the gateway laptop; a native library would be far
faster — the ratio, not the absolute rate, is the H2 figure.

### 3. Live pipeline, back to back (Base Sepolia, WiFi, controlled, N = 30)
- `runner.py --experiment tp --transport wifi --n 30 --gap-min 0 --gap-max 0`, commit e831b13 both
  machines; data `tp_base-sepolia_wifi_20261015T151335Z-82665d.csv` (prefix `tp_`, so `analyze.py`
  never pools it with spaced runs). Channel nonces 159–188. **30/30 ok.**
- **0.50 settled payments/s** (30 in 59.6 s, one every 1.99 s); **exactly one settle in each of 30
  consecutive blocks.** The gateway answers only after `t5` (sealed block, see the correction above),
  and the device sends the next voucher only after the answer, so the prototype pipeline is bound
  to one settlement per Base block (2 s). That is the gateway's sequential design (wait for the
  receipt, fresh tx nonce each time), not the 3-of-3: a pipelining gateway (local nonce counter,
  not waiting per voucher) would lift it toward the on-chain ceiling in §1.
- Latency back to back 924.3 ± 41.2 ms vs 966.5 spaced (n = 60): Welch p = 0.18 — sustained load does
  not slow the individual payment.

### Reading this (H2)
The 3-of-3 has a real, bounded price: +22.7% gas and −18.5% settles per block on chain, 2.7× the
gateway's per-voucher CPU (53/s/core). None of these is what limits this system: the prototype
gateway settles once per L2 block (0.5/s), and with the M4 channel each settlement carries up to
200 ticks, so micropayment throughput is set by off-chain voucher rate — the Pi signs at ~74/s
(13.5 ms, M7) and the gateway verifies at 53/s per core. The 3-of-3 lowers throughput by a constant
factor; it does not destroy it. Not measured: multiple devices or gateways, concurrent channels,
a pipelining gateway.

### Budget after
Gateway holds **63,712,081,784,370 wei** (~0.000064 ETH) on Base Sepolia.

## RPC benchmark — publicnode vs dedicated (Alchemy), read-only (2026-10-15)
- Code: commit **0499e26** (`experiments/rpc_bench.py`). Data: `experiments/analysis/rpc_bench_base-sepolia_20261015T161129Z.csv`
  (every call) and `.json` (medians). Host only is recorded; the dedicated URL is read by name
  (`BASE_SEPOLIA_DEDICATED_RPC_URL`, gitignored `.env`) and never written anywhere.
- Method as in M3 cleanup §2: the relayer's four pre-broadcast calls in its order, one kept-alive
  session per endpoint, 3 warm-up repetitions, then N = 50 repetitions, endpoints interleaved, 0.5 s
  pause. `eth_estimateGas` is of a read-only `channels()` call on the M5 contract (the real
  `settle()` estimate needs three valid signatures). Laptop, home link, Base Sepolia.

| call (median ms, p10–p90) | publicnode | Alchemy |
|---|---|---|
| `eth_getTransactionCount` | 71.8 (66.7–85.2) | 51.7 (47.9–57.4) |
| `eth_estimateGas` | 207.5 (201.5–220.8) | 156.6 (150.0–177.5) |
| `eth_getBlockByNumber(latest)` | 77.0 (70.4–83.6) | 52.2 (48.3–58.7) |
| `eth_maxPriorityFeePerGas` | 69.0 (65.6–74.3) | 51.4 (47.2–56.0) |
| **sum of the four** | **429.2 (414.3–451.0)** | **314.1 (301.2–359.3)** |

0 failures on either. Read-only Flashblocks hint: `pending` was one block ahead of `latest` in
10/10 probes on **both** endpoints, which suggests both serve pre-confirmed state. Whether Alchemy
returns pre-confirmed *receipts* is decided only by a live session (per-row `t4_preconf`).
Not a latency result: no transaction was sent; `eth_sendRawTransaction` and the receipt wait are not
in these numbers. publicnode's sum is higher than the 328 ms in M3 cleanup (different estimate
target, different day).

## Session v2-1 — dedicated RPC (Alchemy) vs same-day publicnode control, with finality observers (2026-10-15)
- Commit **985c64e** both machines (merged exp/finality + exp/rpc + exp/concurrency, v2 prefix, `--rpc-var`).
  Base Sepolia, contract `0xb746…4bF9`, channel `0x69af…20D2`; WiFi; controlled (governor performance,
  powersave disable, per row). Laptop `w32tm /resync` done; residual laptop offset −0.18 s vs
  time.cloudflare.com (per-session clock-offset diagnostic +183 ms); Pi chrony 0.4 ms. Diagnostic only.
- **Prefix `v2_`** (not `m5_`): these sessions never enter summary.csv/tests.csv, which stay byte-identical
  to results-v1 (checked). They feed `rpc_summary.csv`/`rpc_tests.csv` and `finality_summary.csv`.
- Arm 1, control: gateway on publicnode, `v2_base-sepolia_wifi_20261015T163804Z-fe45bc.csv`, nonces 189–218, **30/30 ok**.
- Arm 2, dedicated: gateway on Alchemy (`--rpc-url-var BASE_SEPOLIA_DEDICATED_RPC_URL`, host
  `base-sepolia.g.alchemy.com`, URL never logged — checked logs and /health), `v2_base-sepolia_wifi_20261015T164108Z-63645f.csv`,
  nonces 219–248, **30/30 ok**. Arms run back to back, never overlapping.
- Finality observers (`experiments/finality.py`, poll 2 s = resolution): two per arm, Alchemy and
  publicnode, on the same transactions. 4 × 30 rows, **all `finalized`**, 0 timeouts, 0 reorgs.
  `fin_base-sepolia_wifi_20261015T163813Z-{f8c1d1 (alchemy), c9c882 (publicnode)}.csv`,
  `fin_base-sepolia_wifi_20261015T164117Z-{a5b443 (alchemy), 69b217 (publicnode)}.csv`.

### Provider comparison (mean ± 95% CI, n = 30 each, ms; Welch)
| | publicnode (control) | Alchemy | Alchemy − publicnode |
|---|---|---|---|
| receipt definition (`t4_preconf`) | pre-confirmed 30/30 | pre-confirmed 30/30 | like for like |
| **latency `t4 − t0`** | 901.0 ± 51.0 | **782.4 ± 46.1** | **−118.6, p = 8.3e-04** |
| build + broadcast `t3 − t2` | 674.1 ± 25.2 | **542.1 ± 27.8** | **−132.0, p = 1.5e-09** |
| to sealed block | 2138.3 ± 204.4 | 2190.3 ± 209.4 | +52.0, p = 0.72 |

Alchemy also returns Flashblocks pre-confirmed receipts, so latency compares like for like. The
dedicated endpoint removes ~130 ms of gateway↔RPC time, matching the read-only benchmark (four
pre-broadcast calls, −115 ms, exp/rpc entry). Time to a sealed block does not move: it is set by
Base's 2 s block period. Thesis claim §4.2.3 ("the public RPC is the L2 bottleneck") is supported
for pre-confirmation latency; for sealed-block latency the block period dominates.

### Time to finality, Base Sepolia (ms after `t4`; n = 60 = both arms; per observer)
| observer | `safe` | `finalized` | median finalized | range |
|---|---|---|---|---|
| publicnode | 121,945 ± 7,672 | **1,048,889 ± 28,373** | 1,066,670 | 838,032 – 1,209,582 |
| Alchemy | 76,275 ± 7,650 | 1,309,808 ± 29,060 | 1,311,835 | 1,113,314 – 1,487,064 |

- **Base finality ≈ 17.5 min** after the pre-confirmation (publicnode's earliest report), safe ≈ 1.3–2 min.
- **The provider shifts the reading by ~4.4 min** (finalized) — opposite directions for `safe` (Alchemy
  ~46 s earlier) and `finalized` (Alchemy ~261 s later). A node can only *lag* the chain's true finality,
  never lead it, so the earlier report is the closer upper bound: **true time to finality ≤ ~17.5 min
  (mean)**, and the single-provider gateway would believe it ~4 min late on Alchemy.
- publicnode's `finalized` flipped between two backends on every few polls (4,439 + 3,653 regressions
  counted); the observer records the first report reaching the tx's block, so the leading backend sets
  its number. Alchemy: 0 regressions. Consistent with the read-only lag samples in the exp/finality
  entry (publicnode leading backend 854–1,110 s; Alchemy ~1,334–1,406 s behind latest) — no contradiction.

### Budget after
Base Sepolia gateway **35,885,856,870,265 wei** (60 settles: 2.78e13 wei, within the 2.79e13 estimate).

## Session v2-2 — L1 time to finality: Ethereum Sepolia, WiFi, controlled, N=30 (2026-10-15)
- Commit **615d34d** both machines. Gateway `--env-file .env.sepolia` (host ethereum-sepolia-rpc.publicnode.com),
  contract `0xd0D2…7766`, channel `0x8800…4685`, nonces 63–92, gap 12–24 s. Controlled per row. Laptop −0.13 s vs
  time.cloudflare.com before the start (clock-offset diagnostic +120.7 ms); Pi chrony 0.06 ms. Started
  automatically under the user's pre-approval ("if all checks pass, clock within 0.5 s"); all checks passed.
- Data: `v2_sepolia_wifi_20261015T170546Z-064c00.csv` — **30/30 ok**; observer (`--rpc-env .env.sepolia`, poll 2 s)
  `fin_sepolia_wifi_20261015T170601Z-487aca.csv` — **30/30 finalized**, 0 tag regressions, 0 RPC errors.

### Latency vs the results-v1 L1 WiFi session (same condition, prefix v2, not pooled)
Latency 7537.0 ms mean (sd 3482.6) vs 8736.4 ± 1354.8: Welch p = 0.20 — no contradiction (L1 latency is
dominated by the slot position). Inclusion 6951 vs 8009 ms, p = 0.25. **Build + broadcast 542 vs 682 ms,
p = 2.5e-11** on the same publicnode endpoint: the public RPC answered ~140 ms faster today. Not a change in
any conclusion (build was and is ~7% of L1 latency) but a day-to-day RPC effect, noted as such.

### Time to finality (ms after `t4`, mean ± 95% CI, n; Welch vs Base per Base observer)
| | `safe` | `finalized` | median finalized | range |
|---|---|---|---|---|
| **L1 Ethereum Sepolia** (publicnode, n = 30) | 589,985 ± 42,162 | **972,890 ± 42,128** | 977,119 | 791,080 – 1,150,553 |
| L2 Base Sepolia, publicnode observer (n = 60, v2-1) | 121,945 ± 7,672 | 1,048,889 ± 28,373 | 1,066,670 | 838,032 – 1,209,582 |
| L2 Base Sepolia, Alchemy observer (n = 60, v2-1) | 76,275 ± 7,650 | 1,309,808 ± 29,060 | 1,311,835 | 1,113,314 – 1,487,064 |

- **L1 finalizes in ~16.2 min** (two epochs ≈ 12.8 min plus slot position and the epoch boundary; `safe` ~9.8 min).
- **L2 Base finalizes *later* than L1**: +76.0 s vs the publicnode observer (p = 3.6e-03), +336.9 s vs Alchemy
  (p = 2.3e-19). Expected from the rollup design — a Base block is final only once its batch is posted to L1
  and that L1 block finalizes — but it is the reverse of the latency ranking: **L2 is ~1 s to pre-confirmation
  and ~2.3 s to a sealed block, yet ~1–5 min slower than L1 to finality.** `safe` is the other way round:
  Base 1.3–2 min, L1 ~9.8 min (p ≈ 1e-20).
- Sensor event → finality (`finality_ms`): L1 980,427 ± 42,204 ms; Base 1,049,731 ± 28,371 (publicnode).
- Different days are not involved: both chains measured 2026-10-15, ~25 min apart.

### Budget after
Ethereum Sepolia gateway **49,966,419,633,186,568 wei** (30 settles: 2.65e12 wei, as estimated).

## Session v2-3 — concurrent load, K = 1, 2, 4, 8 devices, pipelining gateway (Base Sepolia, 2026-10-15)
- Commit **c60e32f** both machines. Device side: K processes **on the Pi** (real hardware, sharing its 4 cores
  and the WiFi link), each with its own key (generated on the Pi by `device/keygen_load.py`, passphrase
  generated on the Pi with `--allow-env-password`, user-approved; private keys never left the Pi) and its own
  channel. Gateway: `experiments/concurrency.py serve` with the **separate load key**
  `0x9039bA244196b4102DBb87583Fb499afC33Db78f`, `GATEWAY_PIPELINE=1`, RPC **Alchemy** (`base-sepolia.g.alchemy.com`).
  Every channel is 3-of-3: device_i, the load gateway, the existing merchant `0xc154…9C04`. WiFi, controlled,
  no gap between a device's runs.
- Funding: 0.0005 Sepolia ETH bridged from the L1 gateway to the load key via Base Sepolia's L1StandardBridge
  `0xfd0B…3120` (verified on-chain from both sides), tx `0x73504da1…89319`, arrived after ~6 min.
- Setup (not measured): 8 × `open()` at 149,967 gas, deposits sized for plan A ×1.5; 1.52e13 wei.
- Data: `cc_base-sepolia_k{1,2,4,8}_20261015T19575…/20061…Z-*.csv` (prefix `cc_`, never pooled), analysis
  `experiments/analysis/concurrency.csv`.

### Results (latency/sealed: mean ± 95% CI over gap-free ok rows, ms)
| K | ok / attempted | settled/s | settles per block (max) | latency `t4 − t0` | to sealed block |
|---|---|---|---|---|---|
| 1 | 30 / 30 | 0.51 | 1.00 (1) | 677.3 ± 43.1 (30) | 1966.9 ± 67.5 |
| 2 | 30 / 30 | 1.02 | 2.00 (2) | 671.9 ± 42.7 (30) | 1988.2 ± 75.7 |
| 4 | 40 / 40 | 2.08 | 4.00 (4) | 732.1 ± 54.0 (40) | 1983.4 ± 48.9 |
| 8 | **51 / 80** | 3.86 | 7.29 (8) | 872.8 ± 71.7 (51) | 2024.1 ± 78.9 |

- **Throughput scales linearly with K up to 4** (exactly K settlements per 2 s block, 0 failures, 0 nonce
  resyncs); latency per payment stays ~0.7 s and time to a sealed block ~2 s. The H2 tp_ finding (one settle
  per block) was the sequential gateway, as stated; with pipelining the 3-of-3 contract settles K per block.
- **K = 8: 29/80 failed, all from the RPC plan, not the chain or the contract.** 28 × HTTP 429 "Too Many
  Requests" from Alchemy's free tier (23 `rpc_error` at estimate_gas/fee lookup before a nonce was taken,
  4 `refused` 500s, 1 `receipt_error`), plus 1 `nonce_too_low` caused by that receipt_error. Still 3.86
  settled/s and up to 8 in one block. URL redaction held: rows carry `<rpc base-sepolia.g.alchemy.com>` only.
- **Gateway bug found (pipelining mode only):** the `receipt_error` row (device 4, voucher nonce 17, tx nonce
  159, tx `0x96e030ae…7188`) **did settle on-chain** (receipt status 1, checked on publicnode); only the
  receipt *lookup* got a 429. The nonce manager treats a receipt failure like a failed broadcast, released
  nonce 159, re-allocated it, and the next voucher failed `nonce_too_low`. No funds or payments lost, nothing
  hidden (both rows recorded), but that row is a success recorded as a failure: **K = 8 is 52 settled, not 51.**
  Raw CSV left as written; fix needed before any rerun (a broadcast tx's nonce is consumed whatever happens
  to the receipt poll).
- Latency at K = 1 (677 ms) is below the v2-1 Alchemy session (782 ms): the pipelining path skips the
  per-tx `get_transaction_count` call (local nonce). Same provider, different gateway code path — not a
  contradiction.

### Budget after
Load key **407,761,798,615,875 wei** (spent 9.22e13 incl. 1.1e13 deposits; plan A estimate 1.11e14).

## Session v2-4 — K = 8 rerun on publicnode after the nonce fix (Base Sepolia, 2026-10-16)
- Commit **548892d** both machines (the `_submit_pipelined` fix: a receipt-lookup error no longer releases a
  broadcast tx's nonce; regression test in `gateway/test_pipeline.py`). Same 8 Pi devices, keys and channels
  as v2-3 (`LOAD_CHANNEL_1..8`, no new channels), same load key `0x9039…b78f`, `GATEWAY_PIPELINE=1`, WiFi,
  controlled, no gap. **RPC: publicnode** (`base-sepolia-rpc.publicnode.com`), chosen because the v2-3 K = 8
  failures were the Alchemy free-tier rate limit. n = 8 per device (64 attempts): what the remaining channel
  deposits cover without topping up.
- Checks before start: Pi rebooted (power), governor set back to `performance`, WiFi powersave `disable`,
  Pi chrony 0.1 µs; laptop `w32tm /resync` (admin), stripchart vs time.cloudflare.com +1…+9 ms.
- Data: `cc_base-sepolia_k8_20261016T083643Z-630a7c.csv`, blocks 48185772–48185779.
- `concurrency.py analyze` now groups **per session** and reports `rpcHost`; before, the two K = 8 sessions
  (a day apart) pooled into one meaningless throughput span. K = 1/2/4 and the v2-3 K = 8 row reproduce
  unchanged. results-v1 `summary.csv`/`tests.csv` re-checked identical.

### Results (mean ± 95% CI, n)
| K = 8 | ok / attempted | settled/s | settles per block (max) | latency `t4 − t0` | to sealed block |
|---|---|---|---|---|---|
| v2-3, Alchemy free tier | 51 / 80 | 3.86 | 7.29 (8) | 872.8 ± 71.7 (51) | 2024.1 ± 78.9 |
| **v2-4, publicnode** | **64 / 64** | **4.11** | **8.00 (8)** | 941.0 ± 76.6 (64) | 1995.4 ± 63.5 |

- **0 failures, 0 nonce resyncs, exactly 8 settlements in every one of 8 consecutive blocks.** Throughput
  keeps scaling linearly at K = 8 (K settles per 2 s block for K = 1, 2, 4, 8). The v2-3 K = 8 failures were
  the provider's rate limit, confirmed: the same devices, channels and contract succeed 64/64 elsewhere.
- Latency vs v2-3 K = 8: +68 ms, Welch p = 0.20; sealed −29 ms, p = 0.57. No significant difference, no
  contradiction (v2-1 showed Alchemy ~120 ms faster at K = 1; here the difference is within noise).

### Budget after
Load key **378,086,638,595,465 wei** (spent 2.97e13 for 64 settlements).

## v3-F0 / F1 — gas, v2 vs v3 `payout`, Foundry isolated (local, 2026-11-30)
- **Code:** F1 without consent deadline = commit `430f034` (its snapshot is in that commit). F1 with
  the consent deadline (table below) = **uncommitted working tree on `v3-security`** on top of
  `430f034` — replace with the commit hash once committed. forge 1.8.1, solc 0.8.36. No chain, no funds.
- Method: `forge test --match-contract GasBaselineTest --isolate` (`contracts/test/GasBaseline.t.sol`),
  one fixed lifecycle mirroring `experiments/costs.py` (gateway sends and funds; receiving account
  pre-funded except `settle_first_newmerchant`). v2 = run on the results-v2 contract before F1 →
  `contracts/snapshots/PaymentChannel.v2.json`; v3 = same test after F1 →
  `contracts/snapshots/PaymentChannel.json`.
- Method check (v2 run vs measured Base Sepolia, `experiments/costs.py` `MEASURED_BY_VERSION["v2"]`):
  open_first 167,055 vs 167,067 (−12); open 149,955 vs 149,967 (−12); settle_first 111,453 vs
  111,477 (−24); settle 77,277 vs 77,290 (−13); close_only 143,602 vs 143,590 (+12). Residuals are
  signature calldata bytes, as in the v2 controls (≤ 61 gas).

| call | v2 | v3 (F1 + consent deadline) | Δ | Δ% |
|---|---|---|---|---|
| open_first | 167,055 | 195,920 | +28,865 | +17.28% |
| open (later) | 149,955 | 178,820 | +28,865 | +19.25% |
| settle_first | 111,453 | 112,121 | +668 | +0.60% |
| **settle (later)** | **77,277** | **77,945** | **+668** | **+0.86%** |
| settle_first_newmerchant | 136,465 | 137,133 | +668 | +0.49% |
| close_only | 143,602 | 127,551 | −16,051 | −11.18% |
| close_after_settles | 109,414 | 93,363 | −16,051 | −14.67% |

- The consent deadline (`uint64` in OpenTerms + an `open()` argument) costs **+481 gas on `open` only**
  (F1 at `430f034`: open_first 195,439, open 178,339); settle and close are unchanged.
- Why: `payout` shares a storage slot with `closed`. `open` pays for that slot going zero → non-zero
  plus verifying the merchant's OpenTerms signature and the longer calldata. `settle` already
  loads that slot for `!closed`, so it only pays the extra event word. `close` gets cheaper: v2's
  `closed = true` was a zero → non-zero write to its own slot; in v3 the slot already holds
  `payout`, so the write is non-zero → non-zero.
- Spec E1 hypothesis "settle +~3%": measured +0.86% here (local). E1 still needs the on-chain check.
- Local anvil integration (scratch script, throwaway chain): `m2_setup.py` deploy + open with a
  Python-signed consent (with deadline) → open gasUsed 195,944; a first settle to an empty payout
  account 137,145; funds reached `payout`, merchant signing address unchanged, `Settled.payout` correct.
- E1 on-chain check: `experiments/e1_onchain.py` (7 txs, 10-wei deposits). Dry run on anvil only, so
  far, within ±60 gas of the table (smaller amounts = more zero calldata bytes); its CSV was not kept.
  **Base Sepolia run pending `PAYOUT_ADDRESS` in `.env`.**

## Reproducibility check of the results-v1 / results-v2 tags (2026-11-30)
- Tags: `results-v1` → `d334683` (2026-10-15), `results-v2` → `e0c98cc` (2026-10-16).
- `git worktree add results-v2` + the local `contracts/lib` copy (forge-std 1.16.2, OpenZeppelin
  5.7.0, installed 2026-08-30 with M0 `d91bdbc`): `forge build` ok, **`forge test` 55/55 passed**.
- Deployed vs built runtime bytecode (read-only `eth_getCode`): Base Sepolia
  `0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9` and Ethereum Sepolia
  `0xd0D2D1680c17F1F11d246A80fc1E034c3d067766` are byte-identical to the results-v2 build after masking
  the 7 EIP-712 immutables, except the 32-byte CBOR metadata hash (same solc 0.8.36, same settings).
  The metadata differs because forge writes one remapping with the absolute build path, which was
  `D:/vu/magis` at deploy time and the worktree path in this check. The executable code is identical.
- Every commit cited in this file for v1/v2 sessions is an ancestor of the matching tag. All
  `experiments/results/*` and `experiments/analysis/*` CSV/JSON are byte-identical at HEAD to
  the tags; the only changes since are three re-rendered PDFs
  (`fig_decomposition`, `fig_device_terms`, `fig_latency`, same size) in `d9c2cdd`.
- Gap: `contracts/lib/` is gitignored and not a submodule, so a clean clone of either tag does not
  build without installing forge-std 1.16.2 and OpenZeppelin 5.7.0 by hand.

## Session v3-E1 — v3 gas on real transactions (Base Sepolia, 2026-11-30)
- Commit **0ad7f39** (branch `v3-security`, `contracts/src` clean). `python experiments/e1_onchain.py --yes`,
  RPC publicnode (`base-sepolia-rpc.publicnode.com`). Data:
  `experiments/results/e1_base-sepolia_20261130T173514Z-300acc.csv`.
- **v3 PaymentChannel (Base Sepolia):**
  [`0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8`](https://sepolia.basescan.org/address/0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8)
- Roles: gateway `0xc2084f9f57a0A8470b17054cC96FC0903c84B324` sends and funds (as `experiments/costs.py`);
  merchant `0xc154F645c9f7308C5D5533Da97c97e615BA99C04` signs only; payout
  `0xcE683189FBb20A065DdbFcebd66fB92a683413B2` (fresh, 0 wei before); device = throwaway key for this run.
  **Note (2026-11-30, after the run):** this payout wallet's private key was exposed. It was pasted into
  `PAYOUT_ADDRESS` by mistake and printed by a traceback (`docs/ai_errors.md` #6). E1 measures gas only, so
  the results stand, but this payout was not a cold wallet. It holds 4 testnet wei and is retired. The
  key was never committed (all refs, reflogs and 1,015 unreachable blobs searched). From now on
  `PAYOUT_ADDRESS` = `0x24744b1a9e9A195704a59AA74186829338df61d5`.
  Deposits 10 wei per channel, payments 1-3 wei; payout received 4 wei (expected 4).

| label | tx | gasUsed | Foundry (`snapshots/PaymentChannel.json`) | Δ | v2 real Base Sepolia | Δ vs v2 | l1Fee (wei) |
|---|---|---|---|---|---|---|---|
| deploy | [0x18c8…ce98](https://sepolia.basescan.org/tx/0x18c8587e86434949c44c441320dd90b4d5a0d9affe6d2bc244e26a9d172ace98) | 2,290,527 | – | – | 2,037,870 | +252,657 | 26,885,773,214 |
| open_first | [0x49c3…76f4](https://sepolia.basescan.org/tx/0x49c3b5c7bfd4cd299f7faf1a1ea8bb8f4016c50b7b79604cfa518dc04e5d76f4) | 195,968 | 195,920 | +48 | 167,067 | +28,901 | 1,294,964,117 |
| settle_first_newmerchant | [0x3ea8…9aa7](https://sepolia.basescan.org/tx/0x3ea8d55aa332a153643126782cfcac08b868477898726b4c0cdd38f3e8689aa7) | 137,097 | 137,133 | −36 | – | – | 1,927,952,328 |
| **settle** | [0x582b…b1a4](https://sepolia.basescan.org/tx/0x582bd2a0dea6ab103208e6baad0e2a07346de32937dc59262956975d0881b1a4) | **77,909** | 77,945 | −36 | **77,290** | **+619 (+0.80%)** | 1,913,674,399 |
| close_after_settles | [0x43ef…ace9](https://sepolia.basescan.org/tx/0x43efc43fe09a56b3c226c74d5f048bcec6e937be11cfdf85ea22b6e507abace9) | 93,327 | 93,363 | −36 | – | – | 1,956,508,187 |
| open | [0x3c16…3b52](https://sepolia.basescan.org/tx/0x3c169559ab253c25bd0ce01a85fc9eea6d8a4bc252e26297ceb61b597d043b52) | 178,868 | 178,820 | +48 | 149,967 | +28,901 | 1,294,964,117 |
| close_only | [0xad59…a27](https://sepolia.basescan.org/tx/0xad59b8087931dae257f8ae21a2de2ec69c78a9be8f8f8ceebb82a8e99d337a27) | 127,515 | 127,551 | −36 | 143,590 | −16,075 (−11.2%) | 1,927,952,328 |

- v2 real values: `experiments/costs.py` `MEASURED_BY_VERSION["v2"]["base-sepolia"]` (M4/M5 transactions).
  Foundry differs from real by −36…+48 gas (calldata zero bytes: Foundry uses 1-3 ether amounts, E1 uses
  1-3 wei), the same order as the v2 controls (≤ 61). These seven values are now
  `MEASURED_BY_VERSION["v3"]["base-sepolia"]`.
- Spec E1 hypothesis "settle +~3%": **not confirmed**; real +0.80%. Open +28,901 (+17.3% / +19.3%),
  close_only −16,075. The deploy is +252,657 larger (bigger bytecode: consent verification,
  OpenTerms hashing).
- Effective gas price 6,000,000 wei (0.006 gwei) on every tx. Total spent by the gateway
  **18,644,467,788,694 wei** (execution + L1 data fee + 4 wei net payments; deposits refunded except
  the 4 wei paid). Gateway balance 315,468,394,101,016 → 296,823,926,312,322 wei.
- Not yet done for E1: Ethereum Sepolia controls and the EUR table (`experiments/costs.py` rerun on mainnet
  state with v3) belong to the E1 report step.

## Smoke test v3-S1 — Pi on the F2 + token-bucket code, Base Sepolia settle path (2026-12-01)
Not a reported condition (n = 10 < 30, uncontrolled governor). It checks that the F2 policy does not
reject an honest Pi under real network timing.
- Code **748c171** on both machines. The Pi was moved from `548892d` (`develop`) to a detached
  `748c171` with a git bundle; nothing was pushed.
- No-cost part:
  - Pi device + shared tests: **91/91 passed**.
  - `AgentConfig.from_env()` against the Pi's real `.env` **refuses** it: `PRICE_WEI_PER_KWH=1.4e12`
    disagrees with the default profile `ev_charging`. That is F2-E working as intended. With
    `SERVICE_PROFILE=ev_charging_scaled` it loads (price 1.4e12).
  - Through a gateway on the laptop (local anvil, policy on, submit off), the Pi sent 5 held vouchers
    back to back. All were accepted (`held`, profile `ev_charging_scaled`), round trip 36–62 ms over
    WiFi. A 30-minute-energy voucher got **HTTP 422 `implausible_rate`**.
- Settle part, Base Sepolia, WiFi, publicnode RPC:
  - v3 contract `0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8`; new channel
    `0x69af732caC97151F7bE06C2DeF0E84F222D420D2` for the Pi (`0x8E0EF096D41166B7E5585498E3b6dDe4C843FDA8`),
    opened in [0x2b8b…6087](https://sepolia.basescan.org/tx/0x2b8b9901dd3c5d9bdd7f2d3c6eda40dcb7b0d659c09adebc649a48e726636087)
    (178,868 gas). Deposit 2e12 wei; payout `0x24744b1a9e9A195704a59AA74186829338df61d5`.
  - Gateway: policy on, `GATEWAY_SERVICE_PROFILE=ev_charging_scaled`. Pi overlay `.env.base-sepolia`
    (temporary, removed afterwards).
  - `device/run_batch.py --n 10 --expect-iface wlan0 --gap 2-4 s` was run directly. `runner.py`
    refused because the Pi's `eth0` had no carrier (cable unplugged) and it needs both links to
    switch. Rows were written with the runner's columns.
  - Data: `experiments/results/v3_smoke/v3smoke_base-sepolia_wifi_20261201T114419Z-e1f646.csv`.
  - Conditions: WiFi powersave `disable`, **governor `ondemand`** (reset by the reboot; setting it
    needs sudo beyond `nmcli`).
- **Result: 10/10 settled, 0 policy rejections.** Latency `t4 − t0`: mean 897.0 ms, median 922.5,
  min 700.2, max 1175.2 (n = 10). Gas: first settle (creates the payout account) 137,145; the other
  nine 77,909–77,957.
- **Cost:** 11 transactions (1 open + 10 settles).

  | item | wei |
  |---|---|
  | open fee | 1,867,912,720,114 |
  | settle fees | 19,743,038,347,100 |
  | — of which L1 data fee | 14,711,210,347,100 (≈1.47e12 per settle) |
  | **total fees** | **21,610,951,067,214** |
  | deposit | 2,000,000,000,000 (756,233,800,000 paid to payout; rest still in the open channel) |

  Gateway balance 296,823,926,312,322 → 273,212,975,245,108 wei.
- Today Base's L1 data fee per settle was ≈1.47e12 wei, about 770× E1's ≈1.9e9 (2026-11-30). My
  pre-run estimate (≈6e12 in fees) used E1's L1 fee and was ~3.6× too low. Gas units are unchanged;
  this is why the thesis reports gas, and EUR only for one pinned date.
- Channel ids repeat across deployments: the id is keccak(device, gateway, merchant, index) without the
  contract address, so this channel's id equals the Pi's v2 channel on `0xb746…4bF9`. Signatures are
  still bound to the contract (EIP-712 domain), so it is harmless, but a CSV must always be read
  together with its `contract` column.
- Settle tx hashes (blocks 66017980–66018163): all 10 are in the CSV `txHash` column; first
  `0x1f6c67dc66605cec84b9c310bcb33bef1e7a342306cb27d8dcf3c28b7ea4db6f`, last
  `0xe4b9e3e62644de8fe5451ad3a75b2440d810c89fe5d3c327d56b01bbf96e6597`.

## Smoke test v3-S2 — F3 merchant service on the Pi, no-cost (2026-12-01)
Not a reported condition. It checks the deployed F3 path on real hardware. **No transactions** were
sent (gateway `GATEWAY_SUBMIT=0`); the only chain access was the gateway's free `paid` read on Base
Sepolia.
- Code: Pi on **8520965** (device + merchant service copy under `/opt/magis-merchant`); gateway on this
  PC with 8520965 plus the uncommitted `paid`-priming fix below.
- Deployment verified independently before the run:
  - `magis-merchant` active as `User=merchant`; `/etc/magis-merchant` is 700 merchant:merchant, and
    `merkys` cannot list or read it.
  - The strict key grep under `~` on the Pi is empty; `~/.bash_history` has 0 lines with the key name
    or any 64-hex string.
  - `/health` is 403 from the Pi itself and 200 from the PC (both in the merchant journal).
  - PC: `.env` and `.env.sepolia` hold no key; `.env.attack-sim` holds it and is gitignored.
  - **`MERCHANT_URL` was missing from the PC `.env`** (the deploy doc showed it only as a comment). It
    was added (`http://192.168.32.65:8100`) and the doc now gives the command.
- Channel `0x69af732caC97151F7bE06C2DeF0E84F222D420D2` on `0xA389…6ad8` (from smoke test v3-S1;
  paid 756,233,800,000 wei, on-chain nonce 10). Profile `ev_charging_scaled`. Pi → PC gateway → Pi
  merchant over WiFi, vouchers on the hold path, 0.5 s apart.
- **Attempt 1 found a false `meter_mismatch` on an honest voucher (#12):** device 39,984 mWh vs merchant
  34,818 mWh, allowed ±4,047. Cause: the gateway's first-sight `paid` RPC (F2) ran before the merchant
  was asked, so only the session's first request reached the merchant late (device round trip 389 ms
  vs ~45 ms later). The merchant's session window, anchored at that first request, was ~0.35 s short;
  0.35 s × 14.66 Wh/s ≈ the 5.2 Wh gap. Fix: `GET /channel`, which every device calls before its first
  voucher to resume, primes the policy's `paid` (fresh for 60 s), so the first voucher needs no RPC
  (`docs/ai_errors.md` #16).
- **Attempt 2 (with the fix): 8/8 honest held vouchers countersigned.** gateway → merchant 23.3–30.7 ms;
  device round trip 42.5–52.0 ms (first: 52.0). A +30% over-report was stopped earlier by the gateway's
  F2 rate policy (`implausible_rate`), which is correct but not the merchant check under test.
- **Attempt 3: 8/8 honest held vouchers countersigned** (gateway → merchant 22.7–42.4 ms; device round
  trip 43.4–61.4 ms). A **+8% over-report** (97,620 vs the device meter's 90,389 mWh), inside the
  physical rate limit, got **HTTP 422 `meter_mismatch` from the merchant's own meter**. The last
  honest held voucher (#27) was then still accepted as a resubmission, confirming the two-phase commit
  (`docs/ai_errors.md` #12).
- The merchant's nonces from attempt 1 persist in the running service (it was not restarted), so later
  attempts started the device above them (`NONCE_FLOOR`).

## Independent on-chain check of smoke test v3-S1 (`scripts/verify_onchain.py`, 2026-12-01)
- Read-only. Code: F5 working tree on top of `b8130df`. Independent RPC: Alchemy
  (`BASE_SEPOLIA_DEDICATED_RPC_URL`, host `base-sepolia.g.alchemy.com`); the CSV rows were settled
  through publicnode.
- `experiments/results/v3_smoke/v3smoke_base-sepolia_wifi_20261201T114419Z-e1f646.csv`:
  **10/10 settled rows confirmed**. For each: the tx mined with status 1 to `0xA389…6ad8`, its
  `Settled` event carries the CSV's channel, nonce and cumulativeAmount, and the channel's `paid`
  ≥ the claim.
- Negative control: the last row's tx with a claimed amount 1 wei higher (756,233,800,001) →
  MISMATCH on both the `Settled` event and `paid` (756,233,800,000).

## Smoke test v3-S3 — TLS + signed receipts on the Pi, hold path, no-cost (2026-12-01)
Not a reported condition. No transactions: the smoke gateway ran with `GATEWAY_SUBMIT=0`.
- Code: Pi and PC on **f182841** (F5). The PC also had the uncommitted `load_env` fix below; it
  affects only how the smoke script reads overrides.
- **Deployment verified independently first (F4):**
  - Merchant (Pi, :8100): TLS 1.3 with **mTLS**. The gateway's client cert is accepted (LAN handshake
    10.2 ms). Refused: no client cert, plain HTTP, a TLS 1.2-only client, a client trusting another
    anchor. Journal: `Uvicorn running on https://0.0.0.0:8100` since 15:33.
  - Gateway (PC, :8000): TLS 1.3. Plain HTTP and TLS 1.2 refused. `merchantLink` = mTLS / TLS 1.3.
  - Pi: `~/magis/certs` is 700 and holds only `ca.pem`; `GATEWAY_URL` is https, `DEVICE_TLS_CA` and
    `GATEWAY_ADDRESS` are set; the strict key grep is empty.
  - Gaps found are listed below the results.
- Setup: a separate smoke gateway on **:8001** (TLS 1.3, policy on, submit off, v3 contract
  `0xA389…6ad8`, mTLS to the Pi merchant). The running :8000 gateway is on the v2 contract (see gaps).
  Pi → :8001 over WiFi; channel `0x69af…20D2` (paid 756,233,800,000, nonce 10); profile
  `ev_charging_scaled`; held vouchers 0.5 s apart.
- **LAN TLS handshakes** (`measure_handshake`, probe connections):

  | link | TCP connect | TLS 1.3 handshake |
  |---|---|---|
  | Pi → gateway | 8.4 ms | **8.1 ms** (9.0 ms on an earlier probe) |
  | gateway → merchant (mTLS) | 25.5 ms | **10.1 ms** (10.2 / 14.2 ms on earlier probes) |

- **Results: 10/10 honest held vouchers, every receipt `verified`** (txHash 0 = held), all over **one**
  kept-alive TLS connection:
  - device round trip: mean 50.0 ms (45.8–54.0);
  - gateway → merchant (mTLS): mean 24.0 ms (22.4–26.0);
  - gateway receipt signing: 4.8–6.8 ms;
  - **`t_receipt_verify_ms` on the Pi: mean 19.707 ms (19.433–20.048).**
- **A +10 Wh over-report** (117,930 vs the device meter's 107,930 mWh), on the hold path, got
  **HTTP 422 `meter_mismatch`** (merchant journal: 10 × 200, 1 × 422).
- **Finding: receipt verification costs ≈ 19.5 ms on the Pi** (20 recoveries timed in isolation:
  19.50 ms each). Neither machine has `coincurve`, so `eth_account` uses its pure-Python secp256k1
  backend; the same backend signs every device voucher (`signing_ms` in all v1/v2 data). This is
  40% of the hold round trip, so E2 reports latency with and without it.
- **Finding: the device's `load_env()` returned the file's values, ignoring environment overrides**
  of `GATEWAY_URL` / `DEVICE_TLS_*` / `GATEWAY_ADDRESS` despite its docstring. The first attempt
  therefore went to :8000. That gateway answered `GET /channel` with **503 "could not read channel"**:
  a v3 gateway cannot decode the v2 contract's `channels()`. Fixed (uncommitted; regression test in
  `device/test_agent.py`); the smoke script read `os.environ` directly.
- Deployment gaps found (to fix before a reported run):
  1. **Contract mismatch:** PC `.env` `PAYMENT_CHANNEL_ADDRESS` and Pi `.env` `VERIFYING_CONTRACT` are
     the **v2** contract `0xb746…4bF9`; the merchant signs for v3 `0xA389…6ad8`.
  2. **PC private keys are readable by all local users** (NTFS ACL inherited from `D:\`:
     `BUILTIN\Users = ReadAndExecute`). `make_certs.sh`'s `chmod 600` has no effect on Windows.
  3. `certs/merchant.key` (the Pi merchant's TLS key) and the unused `certs/device-client.key` are
     still on the PC.
  4. The merchant's allowlist startup check (f182841) cannot be observed from outside without a
     restart with a bad entry; enforcement was last seen in the journal at 14:36 (403 for
     127.0.0.1). With mTLS, a client without a cert never reaches the allowlist.

## Experiment day (2026-12-01) — tooling, dry run, PREP block
- Code: tooling `031a7f9`, fixes `f6a9251` / `31dd12e` / `e639384` (both machines). V0 runs from
  `results-v2` (`e0c98cc`) worktrees: PC `../magis-v2`, Pi `~/magis-v2`.
- **Dry run on anvil with the real Pi** (E2 interleaved V0–V3 + V3cc, E3 v3/v2, E4 local + live, E5):
  - Everything ran end to end; dry CSVs were deliberately not kept.
  - It found and fixed: env-only overlay keys dropped by `load_env` (#22), `nmcli` reporting power
    saving as a word, the new-session/first-tick interaction in the live sweep, and the sweep's nonce
    after re-runs.
  - Switch check from the dry E2 CSV: V1 `tls=off`, merchant link off, `receipt=off`; V2 TLS/mTLS,
    `receipt=off`; V3 TLS/mTLS, `receipt=verified` (≈ 19.6 ms); V0 v2 code (settle gas 77,289).
- **V0 legacy merchant key:** `0xe6031146256a4B2dDF421efDAde9572198e44E84`. Generated on the Pi
  (`~/magis-v2/.env`, mode 600), used only by V0's device on the v2 contract, deleted after the day.
  It does not affect results: ECDSA signing and verification cost and the contract's gas do not
  depend on which key signs (same curve, same code path, same calldata size).
- **Live channels** (Base Sepolia; addresses in `experiments/results/e2_channels.json`):

  | name | contract | channel | deposit (wei) | open tx | gas |
  |---|---|---|---|---|---|
  | V1 | v3 `0xA389…6ad8` | `0x431C99840D60b6FfA9dc42Bee858A71Cc8716b7F` | 1e13 | `0x3038949…2743` | 178,856 |
  | V2 | v3 | `0x4707E1d658D2C1941650CCF446E3F7270A52b817` | 1e13 | `0x94cff49…c41c9` | 178,868 |
  | V3 (+V3cc) | v3 | `0xb94E29dB5E0e1Ca0F6BcbBE7bCf83Ca7649c3AEf` | 3e13 | `0xd0d9e4f…a1` | 178,868 |
  | E3 v3 | v3 | `0x1c3236aA47A7155cAbA7955d7c7d1136C9d41138` | 2e13 | `0x780c4a1…f15` | 178,868 |
  | V0 | v2 `0xb746…4bF9` | `0x3a3534e35C31d1770d0630104b7cB7c6c9230069` | 2e13 | `0x9b0eff7…3fc` | 149,967 |
  | E3 v2 | v2 | `0xb40FDA22BCE4702bCe340b7F6Ac9F8F4752e1103` | 2e13 | `0x8223fce…7a` | 149,967 |

- **E4 local sweep** (`experiments/results/e4_local_20261201T141819Z.csv`, 80 trials: in-process
  gateway + merchant + device, simulated clock, 2 s ticks, 50 ms latency, a fresh channel per trial,
  profile `ev_charging_scaled`). Rejecting layer, 5/5 reps identical in every cell:

  | size | early (3rd voucher, ≈ 83 Wh) | late (50th voucher, ≈ 1.4 kWh) |
  |---|---|---|
  | +0.5 % | none | none |
  | +1 % | none | none |
  | +2 % | none | merchant |
  | +5 % | none | merchant |
  | +8 % | merchant | gateway |
  | +15 % | merchant | gateway |
  | +30 % | gateway | gateway |
  | +100 % | gateway | gateway |

  Early, the merchant's absolute allowance (≈ 3.66 Wh) dominates, so up to +5 % is accepted. Late, the
  1.1 % tolerance applies, and from +8 % the gateway's token bucket, which an honest device at full
  power keeps nearly empty, refuses first. Live (dry run), a long-lived channel's bucket is full, so the
  merchant, not the gateway, caught +100 % early: a real difference between a fresh and an aged channel.
- **E5** (`experiments/analysis/throughput_gateway_v3.csv`, `throughput_v3.json`; N = 1000, one core,
  gateway laptop; v2 outputs untouched). Mean ms per voucher: verify device 6.007, policy 0.117,
  verify merchant 5.979, co-sign 4.851, encode 0.866, receipt 4.840 → **base (v2 path) 17.704 ms
  (56 vouchers/s), gateway v3 22.661 ms (44 vouchers/s)**. The merchant's countersign CPU (4.970 ms)
  runs on the Pi in deployment and is not in the gateway figure. Pure-Python ECDSA throughout.
- **E3 deferred:** the Pi governor was `ondemand` (reset by the reboot) and E3 measures per-voucher
  latency. It runs first once the governor is `performance`.
- Preconditions seen: Pi chrony → time.cloudflare.com, 0.04 ms; **PC w32tm → time.windows.com** (last
  sync 15:10 local), a different source than the Pi; all gateways on publicnode; Pi WiFi power saving
  `disable`; eth0 no carrier, route to the gateway via wlan0.

## Experiment day (2026-12-01) — MAIN block: E3, E2, V3 + coincurve, E4 live
- **Code:** `62eee13` on the PC and the Pi (clean); V0 = `results-v2` `e0c98cc` (worktrees `../magis-v2`, `~/magis-v2`).
  Run from 14:33 to 15:13 UTC, one block, nothing in parallel. Base Sepolia, every gateway on
  publicnode. Gateways via `experiments/e2_stack.py`: V0 :8010 (v2, HTTP), V1 :8011 (HTTP, plain
  merchant :8101, receipts off), V2 :8012 (TLS/mTLS, receipts off), V3 :8013 (TLS/mTLS, receipts on).
  The author's :8000 gateway was stopped first.
- **Conditions:** Pi governor `performance` on all cores; WiFi only (eth0 unplugged, `unavailable`); WiFi
  power saving `disable` except during E2 default (`enable`, switched back afterwards and checked).
- **Clocks** (`experiments/results/clock_probe_day.jsonl`, `scripts/clock_probe.py`: NTP-style over one
  SSH session, positive = the Pi is ahead):

  | | start (14:34 UTC) | end (15:12 UTC) |
  |---|---|---|
  | Pi − PC, min-RTT sample | +164.6 ms (RTT 5.3 ms) | +95.8 ms (RTT 0.46 ms) |
  | Pi − PC, median of 50 | +168.3 ms | +100.2 ms |
  | PC `w32tm /stripchart` vs time.cloudflare.com | +0.160 … +0.165 s | +0.089 … +0.092 s |
  | Pi `chronyc tracking` (time.cloudflare.com) | 0.53 ms fast | 0.00002 ms fast |

  The PC was still slewing towards cloudflare (≈ −1.8 ms/min). The Pi stayed on NTP. Per-row
  `clock_offset_ms` (gateway − Pi, from each voucher's own t2/t6 exchange) tracks the slew: E2
  controlled −146.6 → −123.4 (median −132.9), E2 default median −112.9, V3cc median −105.2. **The
  decomposition below converts gateway marks to the Pi clock with each row's own offset.**
  `latency_ms` itself is measured on the Pi and is not affected.
- **Gateway (funder) balance:** 12,854,443,844,882,706 wei at the start, 12,695,899,574,592,732 at the
  end (net −1.585e14 wei, including the E3 refunds to the funder).

### E3 channel mode, 200 ticks realtime (2 s), one close each
| | v3 (hold path: TLS, merchant, receipts) | v2 baseline (vouchers stay on the device) |
|---|---|---|
| files | `e3_v3_20261201T143539Z.csv` (per voucher), `.log` | `e3_v2_20261201T144256Z.log` |
| channel | E3v3 `0x1c32…1138` | E3v2 `0xb40F…1103` |
| per voucher | signing 13.66 ms; hold round trip mean 49.31 ms (median 48.50, max 94.04); merchant 24.04 ms; gateway receipt signing 5.09 ms; device receipt verify 19.77 ms; 200/200 `tls`/`mtls`/`verified`, 0 rejects | signing 13.6 ms per tick, no network |
| close() tx | `0x6965fd3fb9bfdb663807d76b93ddac9347ae7b7fb0bc959e9bce5e7d7d666cba` | `0x14a8dc6c56de4d0f0c838f2bb84f0fe94697776cb13bc67b082960308aa5ce56` |
| close() gas / l1Fee / total fee (wei) | 127,563 / 637,235,148,889 / 1,402,613,148,889 | 168,626 / 431,837,857,903 / 1,443,593,857,903 |
| vs 200 × settle (75,029 gas) | 637.8 gas/tick, 117.6× | 843.1 gas/tick, 89.0× |
| cumulative paid | 8,118,268,200,000 wei | 7,798,281,400,000 wei |

(Per-voucher stats from the CSV, kind `held`; the rest from the logs.)

### E2 latency ablation, interleaved (`experiments/e2_run.py`)
Files: controlled `e2_controlled_V0-V1-V2-V3_20261201T145001Z-737839.csv` (seed 101, batch 5, 6 rounds);
default WiFi `e2_default_V0-V3_20261201T145926Z-474d3f.csv` (seed 102, batch 3, 10 rounds); coincurve
`e2_controlled_V3cc_20261201T150422Z-2d6d05.csv` (seed 103, batch 5). **210/210 `ok`, 0 rejects**;
all 210 settlements confirmed on an independent node (`scripts/verify_onchain.py`, base-sepolia.g.alchemy.com).
Switch check: V1 `tls=off`/`receipt=off`, V2 `tls`/`off`, V3 and V3cc `tls`/`verified`, V0 no columns (v2 code).

latency_ms = t0 (Pi) → t4 receipt as seen on the Pi; mean ± 95 % CI (t), n = 30 each.
Decomposition (ms, means; gateway marks shifted by each row's `clock_offset_ms`): sign = t1−t0;
uplink = t2−t1; gw = t3−t2 (gateway before broadcast: verify, policy, merchant, build, send); chain = t4−t3;
rest = the remainder (return to the Pi).

| WiFi | variant | latency_ms | median | + t_receipt_verify_ms | verify | sign | uplink | gw | chain | rest | gas (median) | l1Fee (median) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| controlled | V0 | 932.3 ± 38.9 | 951.7 | — | — | 13.71 | 20.0 | 685.8 | 206.0 | 6.8 | 77,265 | 3.87e11 |
| controlled | V1 | 919.0 ± 33.1 | 946.7 | — | — | 14.15 | 6.3 | 709.9 | 182.7 | 5.9 | 77,951 | 3.84e11 |
| controlled | V2 | 925.9 ± 35.6 | 943.1 | — | — | 14.17 | 6.3 | 707.3 | 192.2 | 5.9 | 77,957 | 3.82e11 |
| controlled | V3 | 921.8 ± 34.6 | 953.1 | 941.4 ± 34.6 | 19.60 | 14.04 | 7.5 | 701.7 | 191.4 | 7.1 | 77,945 | 4.11e11 |
| default | V0 | 915.4 ± 47.6 | 935.4 | — | — | 13.97 | 19.6 | 686.7 | 188.8 | 6.3 | 77,277 | 3.83e11 |
| default | V3 | 931.8 ± 32.9 | 947.3 | 951.5 ± 32.9 | 19.67 | 14.25 | 6.1 | 693.3 | 212.4 | 5.8 | 77,957 | 3.82e11 |
| controlled | V3cc | 917.4 ± 47.1 | 917.3 | 919.3 ± 47.1 | 1.95 | 2.93 | 5.8 | 697.3 | 205.9 | 5.4 | 77,957 | 3.65e11 |

- **Note (2026-12-01, report step, `docs/ai_errors.md` #26):** the `sign` column above is `t1_wall − t0_wall`;
  the `signing_ms` column (monotonic, the defined measure) is ≈ 0.30 ms lower for V1–V3/V3cc (V3 13.75, V3cc 2.63).
  The report uses `signing_ms` (`experiments/analysis/v3_e2_components.csv`). "±" in this table = 95 % CI half-width (t), not SD.
- V0's larger uplink (≈ 20 ms) contains the legacy device-side merchant countersign (`cpu_countersign_ms`
  mean 13.14) between t1 and the send. In v3 the merchant runs on the Pi as a separate service:
  `merchant_ms` mean 26.55 / 28.19 / 25.35 (V1/V2/V3, controlled) inside `gw`.
- The variants' differences (≤ 20 ms) are well inside the CIs; the chain and the gateway's pre-broadcast
  work (≈ 0.7 s) dominate. V3cc (separate venv, never pooled with V3): signing 2.93 ms vs 14.04,
  receipt verify 1.95 ms vs 19.60.
- **First-voucher false `meter_mismatch`:** 0/6 per variant controlled, 0/10 per variant default WiFi,
  0/6 V3cc; 0 on later vouchers.

### E4 live sweep (`experiments/results/e4_live_20261201T151211Z.csv`, run on the Pi, V3 channel, hold path, no tx)
Sizes 2/8/30 %, positions early (3rd voucher) / late (50th), 3 reps, 15:06–15:12 UTC, run last (order rule).

| size | early | late |
|---|---|---|
| +2 % | none ×3 | none ×3 |
| +8 % | none ×3 | none ×1, merchant ×2 |
| +30 % | merchant ×3 | merchant ×3 |

**Not comparable cell by cell with the local sweep (`docs/ai_errors.md` #23).** All 18 trials ran on one
aged channel (≈ 6.8 kWh from E2/V3cc), and the merchant compares channel totals with 1.1 % tolerance
(≈ 78–97 k mWh there). Accepted over-claims accumulate in the device's total. Results therefore depend
on run order: e.g. +30 % early was refused at device−merchant +85,208 vs allowed 83,247 mWh, mostly
from earlier trials' accepted over-claims. The gateway refused nothing (the aged channel's token
bucket was full, as in the dry run). What the run shows is that, on an aged channel, the merchant's
cumulative check bounds the total accepted over-claim at its channel-level allowance.

## Report step (2026-12-01, after the MAIN block) — E2 statistics, default-WiFi check, E4 live with fresh channels
- **Code:** PC `5d28aa4` + uncommitted `experiments/analyze_v3.py`, `experiments/e4_live_fresh.py` (gateway code
  identical to `62eee13`: `git diff 62eee13 5d28aa4` touches only docs, data, `scripts/clock_probe.py`,
  `scripts/verify_onchain.py`). Pi `62eee13`, clean device code, unmodified `experiments/e4_sweep.py`.
- **Statistics** (`python experiments/analyze_v3.py` → `experiments/analysis/v3_e2_latency.csv`,
  `v3_e2_components.csv`, `v3_e2_welch.csv`, `v3_e2_network.csv`, `v3_e2_first_voucher.csv`,
  `v3_e3_components.csv`, `v3_e4_live_fresh.csv`, `v3_economics.csv`). Raw inputs: the MAIN-block CSVs only.
  - "±" in every earlier summary = half-width of the t-based 95 % CI of the mean (checked: V0 controlled
    932.3 ± 38.9 ↔ SD 104.2, n = 30).
  - Welch, controlled: V0→V1 −13.3 ms (95 % CI −63.3…+36.8, p = 0.60); V1→V2 +6.9 (−40.7…+54.5, p = 0.77);
    V2→V3 −4.1 (−52.7…+44.5, p = 0.87); V0→V3 −10.5 (−61.5…+40.5, p = 0.68). No variant difference detected.
  - Default WiFi (power saving `enable`): **no network spike > 100 ms in any of the 60 rows**; max `network_ms`
    24.9 (V0) / 26.7 (V3). The first-voucher false-reject test (V3 0/10, exact one-sided 95 % upper bound 25.9 %)
    was therefore not exposed to wake-up spikes.
  - Pi `t_receipt_verify_ms` V3 19.60 ± 0.14 vs V3cc 1.95 ± 0.04; device signing 13.75 ± 0.21 vs 2.63 ± 0.21.
- **E4 live, fresh channel per trial** (`experiments/e4_live_fresh.py`; supersedes, for cell-by-cell use, the
  order-dependent first live sweep `e4_live_20261201T151211Z.csv`, #23, which is kept and labelled as such).
  - 18 new v3 channels on `0xA389…6ad8` (one per size × position × rep; addresses and open txs in
    `experiments/results/e4_fresh_channels.json`), deposit 5e12 wei each, opened 15:30 UTC.
    Open gas 178,844–178,868. Fees 27,409,288,693,492 wei (of which L1 data 8,092,120,693,492); deposits
    9e13 wei stay locked in the 18 channels (no `close()` sent; each still `paid = 0`, `nonce = 0`, checked
    on chain after the run). Funder 12,695,899,574,592,732 → 12,578,490,285,899,240 wei (−1.174e14 =
    0.000117 ETH, budget 0.002 ETH).
  - Run 15:31–15:37 UTC, seed 104 (trial order shuffled), one trial at a time, V3 gateway alone on :8013
    (TLS, mTLS merchant, receipts on), hold path, Pi governor `performance` and WiFi power saving `disable`
    checked before every trial, eth0 unavailable. Clock (`scripts/clock_probe.py`): Pi − PC +76.4 ms at
    15:30, +65.3 ms at 15:38 (PC still slewing to time.cloudflare.com; Pi chrony 0.00003 ms). The outcome
    depends only on single-clock durations.
  - Data: `experiments/results/e4_livefresh_20261201T153047Z.csv` (reason text repaired for encoding, #29).

    | size | early (3rd voucher, ≈ 43 Wh) | late (50th voucher, ≈ 0.41 kWh) |
    |---|---|---|
    | +2 % | none ×3 | none ×2, merchant ×1 |
    | +8 % | none ×3 | gateway ×2, merchant ×1 |
    | +30 % | merchant ×3 | gateway ×3 |

  - Live vouchers are 0.5 s apart, so "early"/"late" are ≈ 43 Wh / ≈ 0.41 kWh, not the local sweep's
    ≈ 83 Wh / ≈ 1.4 kWh (2 s simulated ticks). +8 % early = ≈ 3.4 Wh < the merchant's ≈ 4.1 Wh allowance
    there, hence accepted (local: refused at 83 Wh). +2 % late sits on the boundary: refused at +8,543 vs
    ±8,194 mWh. +8 % late: the gateway bucket (≈ 38.5 k mWh left vs 40.5 k billed) and the merchant both refuse;
    which one answers first depends on the bucket's few-percent margin.
- Test suites at the same HEAD: `forge test` 75/75, pytest (gateway, merchant, device, shared, experiments) 278 passed.


## Follow-up (2026-12-01, evening) — key deletion, F7, step-1 preparation
- **V0 legacy merchant key deleted** (author's approval): the `MERCHANT_PRIVATE_KEY` line removed from the Pi's
  `~/magis-v2/.env` (`sed -i`; no value printed). Verified: strict grep
  `grep -rlE '^MERCHANT_PRIVATE_KEY=.+' ~/magis-v2 ~/magis --include='.env*'` prints nothing; no 64-hex string
  in any `.env*` under either tree; `~/.bash_history` 0 lines naming the variable. `sed -i` does not
  securely erase old SD-card blocks; the key was testnet-only and used only on the v2 contract.
- **F7:** `scripts/setup_contracts_lib.sh` (forge-std v1.16.2 `bf647bd…`, OpenZeppelin v5.7.0 `cab1993…`,
  tag + commit pinned) and `scripts/verify_build.py`. Fresh clone of HEAD + script: build ok, `forge test`
  75/75, runtime bytecode IDENTICAL (immutables + metadata masked, 10,335 bytes) to the local build and to
  the deployed `0xA389…6ad8` (read-only publicnode). Local `contracts/lib` ≠ the tags (`docs/ai_errors.md` #30).
  README updated; replication guide `docs/replication.md`.
- **Step 1 (truly default E2, V3 only) prepared, NOT run:** fresh channel `0x6AEfff48007D85e08dD0cD307003346b332b4E97`,
  deposit 1e13 wei, open tx `0x2dce3bab…0e4d`, fee 3,960,214,066,086 wei (`experiments/results/e2_truedefault_channels.json`);
  Pi overlay `~/magis/.env.e2.V3` now points at it (restore with `python experiments/e2_stack.py pi-config`).
  Blocked: the governor needs password sudo on the Pi. V3 gateway stopped.
- **Step 1 run — E2 in the TRULY default Pi configuration (V3 only):** 2026-12-01 20:57–21:00 UTC,
  `python experiments/e2_run.py --wifi default --variants V3 --n 30 --batch 3 --seed 105 --allow-governor`
  with `E2_CONFIG` pointing at `e2_truedefault_channels.json` (channel `0x6AEf…4E97`). Code: PC `5d28aa4` +
  uncommitted analysis/doc files (column `commit` = `5d28aa4-dirty`; gateway code unchanged), Pi `62eee13`.
  Pi governor `ondemand` on 4/4 cores, recorded per row in all 30 rows. **Correction:** it was `ondemand` because the Pi
  had **rebooted at 20:50:57 UTC** (`uptime -s`; cause unknown, not initiated from this session), 6 min before the run;
  `ondemand` is the boot default. The author's command to set it did not apply (the terminal wrapped it onto two
  lines). So the condition is a fresh boot's defaults; the merchant service restarted with the boot
  (`active` afterwards). WiFi power saving `enable` (nmcli 3), recorded per row in all 30 rows. Only the V3 gateway (:8013) running. Clock probe 20:57: Pi − PC +580.4 ms (min-RTT;
  the PC clock drifted again; latency and components are single-clock).
  - Data: `experiments/results/e2_truedefault_V3_20261201T205743Z-658765.csv` (renamed from e2_run's
    `e2_default_V3_…` so it is not mistaken for the day's default run; `wifi_setting` column says `default`).
  - **30/30 ok, 0 rejects.** latency_ms 950.0 ± 43.6 (median 942.4); signing 18.77 ± 3.58 (max 39.0);
    `t_receipt_verify_ms` 32.20 ± 6.33 (max 58.5); network_ms median 14.3, p90 17.5, max 21.3, **0 spikes > 100 ms**
    (first vouchers max 11.9); false `meter_mismatch` 0/10 first, 0/20 later. Stats: `experiments/analysis/v3_e2_*.csv`
    rows `truedefault`.
  - **Cost:** settle gas median 77,933; L1 data fee 2.04e13–2.50e13 wei per settle (≈ 15× the morning). Settle fees
    697,905,107,481,687 wei (L1 683,672,327,481,687) + open 3,960,214,066,086 + deposit 1e13 (paid 2,132,478,600,000 of it).
    Funder 12,578,490,285,899,240 → 11,866,624,964,351,467 wei (−7.12e14 ≈ 0.000712 ETH of the 0.001 budget;
    `docs/ai_errors.md` #31).
  - Restored afterwards: WiFi power saving `disable` (checked), `~/magis/.env.e2.*` back to `e2_channels.json`
    (`e2_stack.py pi-config`), gateway stopped. Governor back to `performance` by the author
    (first attempt wrapped; then via the helper `~/setgov.sh` on the Pi, not in the repo:
    `ssh -t magis-pi sudo sh setgov.sh performance`), 4/4 cores confirmed.

## Pi reboot before the truly-default session; direct WiFi ping test repeated (2026-12-01, evening, no ETH)
- **Reboot:** the Pi booted at **20:50:57 UTC** (`uptime -s`), 6 min before the truly-default E2 session. Cause
  unknown: the journal was not persistent, so the previous boot's log is gone. `vcgencmd get_throttled` = `0x0`
  since boot (no under-voltage or thermal throttling flagged). The day's E2 signing distribution shows no sign of
  throttling either: V3 controlled `signing_ms` 13.75 ± 0.21 (SD 0.57, max 15.0; `experiments/analysis/v3_e2_components.csv`).
  **Persistent journal is now enabled on the Pi** (`/var/log/journal`), so a future reboot's cause can be read.
- **Ping test, results-v1 method** (`docs/measurements.md`, "M5 controlled config", 2026-10-14): PC → Pi `wlan0`
  (192.168.32.65), one Windows ping every 3 s, 10 per setting, power saving on, then off. Script
  `experiments/ping_wifi.py` (checks the Pi's nmcli setting first); data
  `experiments/results/ping_wifi_20261201T211117Z.csv`. 21:11–21:13 UTC; governor `performance`; after each
  nmcli reconnect the link was given ≈ 10 s before pinging. Restored afterwards: power saving `disable`
  (checked), governor `performance`.

  | power saving | 10 pings, ms | > 100 ms |
  |---|---|---|
  | on (`enable`) | 177, 6, 109, 58, 5, 106, 6, 110, 5, 113 | 5/10 |
  | off (`disable`) | 7, 7, 7, 6, 6, 6, 6, 8, 7, 7 | 0/10 |
  | *v1, 2026-10-14, on* | *16, 7, 5, 6, 5, 447, 507, 505, 7, 479* | *4/10* |
  | *v1, off* | *5, 6, 6, 5, 7, 7, 5, 6, 6, 5* | *0/10* |

  The dozing radio reproduces (same share of slow replies), but the delays are ≈ 106–177 ms instead of
  447–507 ms. No Pi kernel/firmware/NetworkManager/wpasupplicant update since 2026-09-20 (apt history), i.e.
  none between v1 and today; the 5 GHz connection profile is the same. Not established: what changed (router
  beacon/DTIM settings or firmware, RF environment).

## First-request delay injection — where the merchant's 0.25 s allowance breaks (2026-12-01, 21:31–21:42 UTC)
- **Code:** Pi `62eee13` + untracked `experiments/e2_delay.py` (sha256 prefix `82f3a257d445b97f`, same file as in
  the repo); PC `5d28aa4` + uncommitted `experiments/e2_delay_run.py`. V3 gateway alone on :8013 (TLS, mTLS
  merchant, receipts on), hold path only. Pi governor `performance`, WiFi power saving `disable` (checked before
  every trial), eth0 unavailable. Clock probe 21:31: Pi − PC +371.3 ms (min-RTT; durations single-clock).
- **Sudo:** the author added `/usr/sbin/tc` to the Pi's NOPASSWD list (`/etc/sudoers.d/090_magis-net`); verified
  with a real netem add/remove after `sudo -k` (my first check was not valid, `docs/ai_errors.md` #33).
- **Method:** per trial one session: `GET /channel` (primes the TLS connection and the gateway's `paid`), new
  meter session, `tc qdisc replace dev wlan0 root netem delay <d>ms` → first held voucher → `tc qdisc del`
  (back to `fq_codel`), then 2 more held vouchers 2 s apart. Netem delays every Pi egress packet while it is on,
  so the first request reaches the gateway (and so the merchant) ≈ d late. **Independence:** the merchant's
  state is in memory (`docs/decisions.md`) and was reset by the 20:50:57 UTC reboot, so each fresh trial used a
  channel the merchant had not seen since (22 existing: 18 E4, E2 V1/V2/V3, smoke `0x69af…`; 37 opened here),
  once. Order shuffled (seeds 106, 107). After every run `tc qdisc show dev wlan0` = `fq_codel` only (checked).
- **Channels opened:** 37 on `0xA389…6ad8`, deposit 3e11 wei each (`experiments/results/e2_delay_channels.json`:
  addresses, txs, fees, the oracle projection before each open). Cap 3e14 wei (fees + deposits), oracle
  (`getL1FeeUpperBound`) read before each open. Fees 271,494,592,972,879 wei (L1 per open 4.93e12–6.90e12) +
  deposits 1.11e13 = **282,594,592,972,879 wei (0.000283 ETH)**. Funder 11,866,624,964,351,467 →
  11,584,030,371,378,588 wei (matches). No settle sent.
- **Fresh trials** (`experiments/results/e2_delay_fresh_20261201T213145Z.csv`, `…T214007Z.csv`; summary
  `experiments/analysis/v3_e2_delay.csv`, exact two-sided 95 % CI):

  | delay | refused (`meter_mismatch`) | 95 % CI | first-voucher round trip, median |
  |---|---|---|---|
  | 0 ms | 0/10 | 0–31 % | 91 ms |
  | 100 ms | 0/10 | 0–31 % | 352 ms |
  | 200 ms | 0/10 | 0–31 % | 651 ms |
  | 225 ms | 0/3 | 0–71 % | 721 ms |
  | 250 ms | 0/3 | 0–71 % | 764 ms |
  | 275 ms | 1/3 | 1–91 % | 808 ms |
  | 300 ms | 8/10 | 44–97 % | 866 ms |
  | 500 ms | 10/10 | 69–100 % | 1,265 ms |

  Every refusal came at the **second** voucher; the first always matched (the merchant starts its window one tick
  before the request it receives). Refused at 275/300 ms: shortfall 4,475–4,624 mWh vs allowed 4,364–4,372; at
  500 ms 7,037–7,940 vs 4,389–4,404 (`v3_e2_delay_refusals.csv`). The allowance at the second voucher is
  3,664 + 1.1 % of the session's ≈ 64 Wh ≈ 4.37 Wh, i.e. ≈ 0.30 s at the profile's max rate (14.66 Wh/s): the
  measured break (onset 275 ms, 8/10 at 300 ms) is that, with the meters' ±0.5 % gains deciding cases near it.
  The round trip grows ≈ 2.5–3× the injected delay because netem delays every egress packet (request
  segments, ACKs, and the Pi merchant's reply to the gateway); only the request's arrival moves the anchor.
- **Aged channel** (`experiments/results/e2_delay_aged_20261201T214148Z.csv`, `v3_e2_delay_aged.csv`): 10
  sessions in a row at 300 ms on `0x6AEf…4E97` (merchant had its 10 truly-default sessions, channel total
  ≈ 2.1 kWh). Sessions 1–6 accepted; **7–10 refused** at their second voucher: shortfall 28,770–29,395 mWh vs
  allowed 27,220–28,131. Each accepted 300 ms session leaves ≈ 4.5 Wh of shortfall in the channel total (#15
  design), while these 3-voucher sessions grow the 1.1 % allowance by only ≈ 0.3 Wh each; once refused, the
  shortfall stays (the refused voucher is not committed) and the allowance creeps up ≈ 0.3 Wh per session.

## v3.1 G4 experiment day (Base Sepolia, 2026-12-02) — P4, P5, ai40 check, then live P1 → P6 → closes → P2 → P3
Plan and decisions: `docs/experiment-day-v3_1.md`, `docs/decisions.md` ("v3.1 G4", D1–D4). Branch `v3.1-profiles`.

- **Code (every live row):** PC `dcac498` + uncommitted working tree (rows say `dcac498-dirty`), Pi `dcac498` +
  the same uncommitted files synced by `experiments/p1_stack.py sync-pi`; code hash over `device/ shared/ config/
  merchant/` **`c9a707b97a417d19` on both machines** (checked in every pre-flight). Pi merchant services:
  `/opt/magis-merchant/app` updated by the author's re-run of `deploy/setup_v3_1_merchants.sh` after the #46 fix
  (four env files kept, same four addresses, five services active).
- **Conditions (every pre-flight, `experiments/results/g4_check_P{1,6,2,3}_*.json`, all PASS):** Pi governor
  `performance`, WiFi power saving `disable`, `wlan0` qdisc `fq_codel` (no netem), route to the PC via `wlan0`,
  chrony on the Pi synchronised to time.cloudflare.com (≤ 0.12 ms). Clock probe Pi − PC at min RTT: **−49.4 ms
  (P1), −52.0 (P6), −50.5 (P2), −42.1 (P3)**. The PC clock was re-synced since the dry run (+370 ms then); latency_ms
  is Pi-monotonic and the decomposition uses each row's `clock_offset_ms`.
- **Stack:** gateways on the PC :8020–:8024 (ev, toll, sensor, agent, sensorfault), TLS device → gateway, mTLS
  gateway → Pi merchant (`merchant_location = pi_separate_process`), receipts on, one RPC node
  (base-sepolia-rpc.publicnode.com), contract `0xA389…6ad8`. P3 only: PC-side "attestor agrees" instances
  (`experiments/rate_attestors.py`, toll :8111 `0x227c…F03b`, agent :8131 `0x81de…271c`, throwaway keys deleted
  after P3, plain HTTP on 127.0.0.1, `merchant_location = pc_rate_attestor`) behind gateways :8025/:8026.
- **Offline first (no Pi, no testnet ETH):** P4 mainnet cost simulation at the 2026-10-14 reference blocks
  (`experiments/p4_costs.py`; `experiments/analysis/v3_1_p4*.{csv,json}`; validation rule passed), P5 gateway work
  N = 1000 in one run (`experiments/p5_throughput.py`; `v3_1_p5*.{csv,json}`), ai_errors #40 deposit check
  (`v3_1_ai40_check.json`: 305 vouchers/trials, 0 above deposit).

| block | UTC | seed | what | result | files |
|---|---|---|---|---|---|
| P1 | 05:44:26 opens, 05:44:42–05:56:40 | 2026120201 | 4 profiles × 10 rounds × 3 settles, seeded order | **120/120 settled, 0 refused** | `v31_P1_20261202T054434Z.csv` |
| P6 | 05:57:19–05:57:51 | 2026120206 | ev_charging_scaled, 30 payments, no pauses | **30/30 settled** | `v31_P6_20261202T055711Z.csv` |
| closes | 05:58:07–05:59:01 | – | close P1 (4) and P6 (1) | 5/5 closed | `v31_close_P1_…T055757Z.csv`, `v31_close_P6_…T055851Z.csv` |
| P2 | 05:59:38–06:08:25 | 2026120202 | 4 profiles × 50 held ticks + `close()` | **200 held, 0 refused, 4 closed** | `v31_P2_20261202T055928Z.csv` |
| P3 | 06:10:11–06:52:36 | 2026120203 | 15 cases × 3, fresh channel each, hold path | **45/45 refused, 0 honest refused**; 44/45 at the expected layer (#47) | `v31_P3_20261202T061011Z.csv`, `v31_P3_vouchers_…jsonl` |

- **Channels** (`experiments/results/v3_1_channels.json`: addresses, open txs, fees): P1 4, P6 1, P2 4, P3 45.
- **On-chain checks (independent RPC, base-sepolia.g.alchemy.com, read-only):** P1 120/120 and P6 30/30 settles,
  all 9 closes (P1, P6, P2) confirmed (`v31_verify_onchain_20261202T065458Z.txt`); P3 45/45 channels `paid = 0`,
  `nonce = 0`, open, 1.98e14 wei locked (`v31_P3_verify_20261202T065334Z.json`, D4).
- **Spend (one account = funder = gateway):** 11,584,030,371,378,588 wei before P1
  (`preflight_v3_1_P1_20261202T054415Z.json`) → 10,437,033,333,940,721 after (`preflight_v3_1_after_g4_20261202T065600Z.json`):
  **1,146,997,037,437,867 wei (0.001147 ETH, 9.9 %)** = fees 939,269,309,437,867 (P1 opens 16.6e12 + settles
  580.5e12 + closes 17.1e12; P6 3.7e12 + 125.0e12 + 4.2e12; P2 opens 13.7e12 + closes 18.0e12; P3 opens 160.4e12)
  + paid to the merchants' payout 9,727,728,000,000 + P3 deposits locked 198,000,000,000,000. Reconciles to 0 wei.
  Pre-flight per block: `preflight_v3_1_{P1,P6,P2,P3}_*.json`, all within the 50 % rule.
- **STOP rules:** none triggered (no block with > 2 honest refusals; no honest trial failed; no results-v1/v2/v3
  file modified). One P3 trial off the predicted layer, explained (ai_errors #47), not a contradiction.
- **Analysis (G5):** `experiments/analyze_v3_1.py` → `experiments/analysis/v3_1_p1_{latency,components,gas,welch}.csv`,
  `v3_1_p1_latency.png`, `v3_1_p2.csv`, `v3_1_p3.csv`, `v3_1_p6.csv`, `v3_1_g5.json`. Report: `docs/report_v3_1.md`.

## v3.1 follow-up checks (2026-12-02, after the experiment day; read-only, nothing live)
Asked by the author before reviewing `docs/report_v3_1.md`.
- **Denim / `t4`:** Base Sepolia activated Denim on 2026-10-21 18:00 UTC (https://docs.base.org/upgrades/denim/200ms-blocks:
  canonical 200 ms blocks, Flashblocks retired, header timestamps still whole seconds). `experiments/denim_t4_check.py`
  (files only) → `experiments/analysis/v3_1_denim_t4_check.csv`: v2 `cc_*` files (2026-10-15/16, before Denim) block
  period 2.0 s, receipt ahead of the node's head in 100 % of rows, `t5 − t4` 1,094–1,310 ms; v3 E2 and v3.1 P1/P6 (after)
  0.20 s, head already at the receipt's block in 100 %, `t5 − t4` 68–75 ms. Base finality was measured only before Denim
  (v2-1). `docs/ai_errors.md` #48 extended.
- **P4 baseline:** `experiments/p4_baseline_compare.py` (temporary Foundry project; five builds checked byte-identical to the
  repo / results-v2 builds; `eth_simulateV1` at Ethereum 26,192,178 via eth.drpc.org and Base 52,604,441 via
  mainnet.base.org; local anvil `--steps-tracing`) → `experiments/analysis/v3_1_p4_baseline_compare.json`,
  `v3_1_p4_baseline_compare_gas.csv`. Later-settle overhead, Ethereum: v2 as reported +14,301 (+22.7 %), v2 like for like
  +14,245 (+22.6 %), v3 like for like +16,247 (+26.4 %). Cause: v3 `payout` shares slot 7 with `closed` (warm read) while
  v2's receiver `merchant` had its own slot (cold read in the baseline); SLOAD cold 7/6 (v2 3-of-3/baseline) vs 7/5 (v3).
  `docs/ai_errors.md` #49.

## Invariant tests and mutation check (2026-12-08, local only, no chain)
Branch `foundry_tests`; commit `80ed26e` + uncommitted invariant-suite files (author commits; the commit that
adds them is the one to cite). forge 1.8.1 (`982849d`), solc 0.8.36, AMD Ryzen 5 5500, Windows. Contract
unchanged (`git diff results-v3 -- contracts/src` empty). Description: `docs/invariants.md`.
- **Paper campaign**, 21:13 UTC: `python scripts/invariant_run.py --profile paper --out
  experiments/results/invariant_paper_2026-12-08.txt`: 2,000 runs × depth 200, seed `0x5eed2026`, 400,000 calls,
  0 reverts, I1–I6 no violation, coverage check PASS, 1,434 s.
- **Mutation check**, ~20:00–21:10 UTC (final of three runs; the first two led to handler fixes #51, #52, #54):
  `python scripts/mutation_check.py --matrix --out experiments/results/mutation_2026-12-08.md`: fast profile,
  seed `0x5eed2026`; 9/9 mutants detected; isolated matrix in the file; raw logs `mutation_2026-12-08_logs/`.
- **Suites**: `forge test` 76/76; `pytest -q` 409 passed, 1 skipped
  (`experiments/results/invariant_suite_summary_2026-12-08.txt`).
- **Reproducibility**: the seeded campaign is not bit-for-bit reproducible with forge's default fuzz dictionary
  (`docs/ai_errors.md` #55); byte-identical with `dictionary_weight = 0`.
- **paper-repro A and B** (2026-12-08, 21:58 and 22:21 UTC): `python scripts/invariant_run.py --profile
  paper-repro --out …_{a,b}.txt --keep-stats …_{a,b}_stats.jsonl`: each 400,000 calls, 0 reverts, I1–I6 no violation,
  coverage PASS, 1,393 s / 1,391 s; stats byte-identical (sha256 `df10b5fd…1699e26`).
- **Mutation check, dictionary off** (22:44 UTC): `python scripts/mutation_check.py --no-dictionary --out
  experiments/results/mutation_nodict_2026-12-08.md`: 9/9 detected.
