# Invariant (stateful fuzz) testing of `PaymentChannel`

Six safety properties of `contracts/src/PaymentChannel.sol`, checked by Foundry invariant testing,
plus a mutation check showing that the campaign detects deliberately injected faults. The contract
was not changed for this work (`git diff results-v3 HEAD -- contracts/src` is empty).

Files:
- `contracts/test/invariant/ChannelHandler.sol`: the handler (actors, actions, ghost state, model);
- `contracts/test/invariant/PaymentChannel.invariant.t.sol`: I1–I6, `invariant_callSummary`, `afterInvariant`;
- `scripts/invariant_run.py`: runs a campaign and the coverage check, writes a result file;
- `scripts/invariant_coverage_check.py`: campaign-level non-vacuity floors;
- `scripts/mutation_check.py`: the nine mutants M1–M9;
- results: `experiments/results/invariant_paper_<date>.txt`, `experiments/results/mutation_<date>.md`.

This is testing, not a formal proof. "No violation found" below always means: no violation in the
stated number of handler calls, over the sequences and actors the handler can generate.

## 1. Set-up

**Actors** (fixed keys, all EOAs): 3 devices, 2 gateways, 3 merchants, 3 funders, 1 attacker. Every
channel gets its own fresh `payout` EOA that is no other actor, so a payout's balance is attributable
to exactly one channel.

**Actions** (the only fuzz targets; `targetContract` is the handler, `targetSelector` its six actions):

| Action | What it does |
|---|---|
| `openChannel` | valid `open()` with the merchant's `OpenTerms` consent; deposit in [1 wei, 100 ether]; at most 32 channels (2 opened in `setUp`) |
| `openAttack` | invalid `open()`: consent signed by another merchant or the attacker; funder substitutes its own address for the consented `payout`; expired consent; `payout = 0` |
| `settle`, `close` | 40 % honest (all three signatures valid, correct voucher, live channel), 60 % attack. Half of the attacks are *single-deviation*: exactly one of 11 things is wrong (the device, gateway or merchant signature; one of the seven voucher faults below; or the target is a closed channel and everything else is valid), so every check is exercised on its own. The other half draw, per signer, one of valid / another actor of the same role / attacker / corrupted (empty, one byte flipped, high-s malleated twin), and one voucher mode: correct / stale nonce / amount ≤ paid / amount > deposit / `channel` field of another channel / expired deadline / signed for another chainId / signed for another deployment's address. If the draw has no deviation, a voucher-field deviation is forced. `msg.sender` is the channel's gateway, the attacker, the funder, the device or the other gateway. Attacks also target closed channels. |
| `replay` | resubmits an earlier accepted voucher with its original signatures, via settle or close, to the same channel or with the `channel` field pointed at another channel |
| `warp` | advances time by 0–2 days, so deadlines and consents expire |

Mode selectors are hashed inside the handler, so the fuzzer's preference for edge values (0, 1, max)
does not skew the 40/60 split or the mode distribution; amounts and nonce steps are passed raw, so
the fuzzer can still steer them to boundaries.

**Model.** For each settle/close/replay the handler decides from its own ghost state, not from the
contract, whether the call is *authorised*: the target channel is known and not closed,
`block.timestamp <= deadline`, all three signatures are by the target channel's device, gateway and
merchant under this deployment's EIP-712 domain, `paid < cumulativeAmount <= deposit`, and
`nonce > last nonce`. For `open()` only the honest action is authorised.

Every contract call goes through `try/catch`, so the handler never reverts; the campaign uses
`fail_on_revert = true`, so a revert would expose a handler bug.

## 2. Properties

| ID | Property | Checked as | Thesis abuse cases it covers |
|---|---|---|---|
| I1 | **Conservation of funds.** Per channel, what the payout received plus what the funder got back plus what is still escrowed equals the deposit; the contract's `paid` equals what the payout received. Globally, the contract holds exactly the unspent deposits of open channels. | per channel: `ghostPaidOut + ghostRefunded + (closed ? 0 : deposit − paid) == deposit` and `ch.paid == ghostPaidOut`; global: `address(pc).balance == Σ_open (deposit − paid)` | 4 (non-monotonic amount), and every case whose success would move value |
| I2 | **Funds go only to `payout`; the remainder only to the funder.** | `ghost_wrongRecipient == 0` (after every call, no tracked address other than the expected recipients gained balance: all actors, every payout, the other deployment, `address(0)`, the handler, `msg.sender`); `ghost_amountMismatch == 0` (payout got exactly the delta, funder exactly `deposit − amount` at close); `payout.balance == ghostPaidOut` per channel | 1, a (stolen Pi cannot redirect funds), b (payout substitution) |
| I3 | **Nothing moves without all three valid signatures and a valid voucher; no channel opens without valid consent.** | `ghost_unauthorizedSuccess == 0`: the contract never accepted a call the model does not authorise | 1, 2, 3, 4, 5, 6, 7, b |
| I4 | **Monotonicity.** `paid` and `nonce` of every channel never decrease. | `ghost_monotonicViolation == 0`, compared after every call | 3, 4 |
| I5 | **A closed channel never changes.** | `ghost_closedMutated == 0` (no call accepted on a closed channel) and, per closed channel, the full `channels()` tuple and the payout balance equal their snapshot taken at close | 3 (replay after close) |
| I6 | **Solvency.** The contract can always pay back every open channel's remainder. | `address(pc).balance >= Σ_open (deposit − paid)` | all (stated separately from I1 so it is visible on its own) |

Thesis abuse cases, as numbered in this repository: 1–7 are the CLAUDE.md M6 cases (1 gateway-only
signature, 2 forged device signature, 3 replayed voucher, 4 non-monotonic amount, 5 expired deadline,
6 voucher from another channel, 7 voucher from another chainId); a and b are the two contract-level v3
cases of `docs/report_v3.md` (a stolen Pi with device and merchant keys, b changing `payout`). The
other v3 cases (c–h) are off-chain checks and outside this suite.

**Non-vacuity.** A campaign could pass simply because nothing ever succeeds. Three layers guard
against that:
1. `afterInvariant()` asserts per run that every authorised call was accepted
   (`ghost_honestRejected == 0`);
2. it appends the run's action statistics to `contracts/cache/invariant/stats.jsonl`;
3. `scripts/invariant_coverage_check.py` aggregates them and fails if successful open/settle/close or
   any attack mode falls below its floor (about 1/10 of the design rate, as a fraction of all calls;
   the derivation is in the script's docstring), and checks that its totals equal forge's call count.

The isolated per-invariant matrix of `scripts/mutation_check.py` (and only it) sets
`INVARIANT_MATRIX_NO_AFTER=true`, which switches off layer 1's assertion so that a mutant that also
breaks liveness cannot stop a single-property campaign before that property has been checked.

## 3. Results

All on 2026-12-08, forge 1.8.1, AMD Ryzen 5 5500, Windows; working tree on commit `80ed26e` plus the
(then uncommitted) files of this work.

**Paper campaign** (`experiments/results/invariant_paper_2026-12-08.txt`): profile `paper`, 2,000 runs ×
depth 200, fuzz seed `0x5eed2026`: **400,000 handler calls, 0 reverts, no violation of I1–I6**, wall
time 1,434 s. Forge 1.8.1 runs all six invariants in one campaign and checks every one of them after
every call, so each property was checked after each of the 400,000 calls. Coverage check: PASS.

| Action / attack | Attempts | Accepted | Rejected |
|---|---|---|---|
| honest open | 66,937 calls (8,559 skipped at the 32-channel cap) | 58,378 | 0 |
| honest settle | 27,581 (247 skipped: no live channel) | 27,334 | 0 |
| honest close | 27,900 (237 skipped) | 27,663 | 0 |
| attack settle / close | 38,872 / 39,165 | 0 | 78,037 |
| … on a closed channel | 19,409 | 0 | 19,409 |
| … single deviation (11 dimensions) | 37,650 (2,385–5,473 each) | 0 | 37,650 |
| open attacks (wrong signer / payout mismatch / expired consent / zero payout) | 14,342 / 14,621 / 21,399 / 16,276 | 0 | all |
| replays (same settle / same close / other channel settle / close) | 13,909 / 13,965 / 20,456 / 15,596 | 0 | all |

Honest share of settle/close calls: 55,481 of 133,518 = 41.6 % (design 40 %).

**Mutation check** (`experiments/results/mutation_2026-12-08.md`, raw forge output of all 70 campaigns
in `mutation_2026-12-08_logs/`): fast profile (256 runs × depth 50 = 12,800 calls), seed `0x5eed2026`.
**All 9 mutants detected.** Isolated matrix (each property alone):

| Mutant | Fault | Detected by (each alone) |
|---|---|---|
| M1 | gateway signature check removed | I3 |
| M2 | merchant signature check removed | I3 |
| M3 | device signature check removed | I3 |
| M4 | `settle()` pays `merchant` instead of `payout` | I2 |
| M5 | `cumulativeAmount <= deposit` removed | I1, I3, I6 |
| M6 | `v.nonce > ch.nonce` removed | I3, I4 |
| M7 | `close()` refunds `msg.sender` instead of `funder` | I2 |
| M8 | `close()` does not set `closed` | I1, I3, I5, I6 |
| M9 | `open()` does not check merchant consent | I1, I3 |

Full suites with the invariant test added: `forge test` 76/76 (the 75 unit tests + 1 invariant test);
`pytest` 409 passed, 1 skipped (unchanged). Summary: `experiments/results/invariant_suite_summary_2026-12-08.txt`.

**Reproducibility.** The fixed seed fixes forge's random generator, but forge 1.8.1's campaign is not
bit-for-bit reproducible with the default fuzz dictionary (`dictionary_weight = 80`): two runs with the
same seed produced identical action counts but different arguments from the third run on (checked by
hashing the per-run statistics). With `dictionary_weight = 0` two runs were byte-identical. The
dictionary draws values seen during execution, so the divergence is in forge, not the handler (which
has no clock or other non-deterministic input). A rerun with the same seed therefore reproduces the
setting and the expected statistics, not the exact call sequence.

**Reproducible companion campaign** (profile `paper-repro`: identical to `paper` except
`dictionary_weight = 0`; same handler, invariants and seed), run twice on 2026-12-08 (21:58 and 22:21 UTC):
`experiments/results/invariant_paper_repro_2026-12-08_{a,b}.txt` with their per-run statistics
`…_{a,b}_stats.jsonl`. Each: **400,000 calls, 0 reverts, no violation of I1–I6**, coverage check PASS,
≈ 1,390 s. The two statistics files are **byte-identical** (sha256 `df10b5fd…1699e26`) and the forge
outputs are identical apart from wall-clock times. Honest settle/close accepted 25,523 / 25,624; attacks
81,377, all rejected.

**Mutation check without the dictionary** (`experiments/results/mutation_nodict_2026-12-08.md`, fast
profile, `dictionary_weight = 0`): **all 9 mutants detected**, each by the expected property (M1–M3, M9:
I3; M4, M7: I2; M5: I3, I6; M6: I3, I4; M8: I3, I5, I6). Detection therefore does not depend on the
fuzz dictionary.

## 4. Limits

- **Testing, not a proof.** The properties are checked on the sequences the handler generates
  (actions above, bounded parameters, at most 32 channels, a depth of 50 or 200 calls per run). A
  violation that needs a sequence the handler cannot produce would not be found.
- **Modelled actors only.** 3 devices, 2 gateways, 3 merchants, 3 funders, 1 attacker, all EOAs.
  Payouts and funders are EOAs: a payout or funder that is a contract (which could re-enter, or revert
  when receiving funds, blocking settle/close for that channel) is not exercised. Re-entrancy is
  therefore not tested here.
- **Cryptography assumed.** ECDSA (secp256k1) and keccak256 are treated as secure; the attacker cannot
  forge signatures or find collisions. Signatures are "foreign key", "attacker key" or corrupted
  (empty, one flipped byte, high-s twin), not adaptively forged.
- **Model = specification.** The handler's notion of "authorised" mirrors the intended rules. A rule
  that is wrong in both the specification and the contract would not be detected.
- **Forced ETH is not modelled.** The contract has no `receive`/`fallback`; ETH can still be forced in
  by `selfdestruct` or as a block reward. The handler never does this, so I1's global equality holds in
  the model; I6 (`>=`) would be unaffected by such ETH.
- **No unilateral close, by design.** `close()` needs the same three signatures as `settle()`. A
  counterparty that stops signing leaves the remainder escrowed; liveness is not a property here.
- **A fully paid channel cannot be closed.** `close()` requires `cumulativeAmount > paid`, so once
  `paid == deposit` no voucher can close the channel. Nothing is lost (the remainder is 0), but the
  channel never becomes `closed`. Observed while building the handler (honest closes are skipped for
  such channels); a liveness note, not a safety violation.
- **Consent reuse is allowed by design.** One `OpenTerms` consent can open several channels until its
  deadline; every such channel is funded by its funder and pays the consented `payout`.
- **Chain-level behaviour is not exercised.** Reorgs, gas limits, the L2 sequencer and real
  `chainId` changes (the domain is tested with a hand-built separator for chainId + 1).
