# Design decisions — prototype v3

Decisions taken while implementing `docs/prototype_v3_spec.md`, with the reason for each.
Newest phase last.

## Process (2026-11-30)

- **No legacy modes in the code.** Results v1/v2 stay reproducible from the git tags
  `results-v1` / `results-v2` (the contract, scripts and data at those tags are untouched).
  Note: `main`'s HEAD is `Revert "Merge branch 'develop'"`, so the tags, not `main`, are the
  reference. The spec's `--legacy-merchant` flag (F3) will therefore not be built.
- **`demo/` deleted** (author's decision: not part of the measurements). This also removes the
  only place that needed the merchant key on the gateway PC by design (its collusion demo).

## F1 — separate payout address

1. **Consent design: the merchant's EIP-712 signature over
   `OpenTerms(device, gateway, merchant, payout)`, checked in `open()`.** This is the spec's
   recommended option. `chainId` and `verifyingContract` are not struct fields: they are bound
   by the EIP-712 domain separator, the same way as for vouchers, which is equivalent and
   standard. Tests: `test_consentFromAnotherChainReverts`, `test_consentForAnotherDeploymentReverts`.
   - *Simpler alternative considered and rejected:* no on-chain consent, and the merchant
     service refuses to countersign vouchers on a channel with a foreign `payout`. That
     blocks the attack too, but only while the merchant software behaves. The contract check
     holds regardless of off-chain code, which is the same standard as H2.
   - *Alternative rejected:* the payout wallet itself signs the consent. Stronger against a
     stolen merchant key, but the "cold" wallet would then have to sign every channel opening,
     so it would not stay cold.
2. **No nonce or deadline in OpenTerms.** Reusing a consent only opens another channel with
   the same participants that pays the same `payout`, funded by whoever reuses it. That gains
   the reuser nothing.
3. **`payout ≠ merchant` is not enforced on-chain.** The contract enforces only `payout ≠ 0`, as
   the spec asks. A merchant may consent to anything. The experiment scripts
   (`scripts/m2_setup.py`) refuse a payout equal to any signer or the funder, because that would
   recreate v2's exposure.
4. **Storage layout: `payout` is the last field, packed with `closed` in one slot.** `settle()`
   already reads that slot, so paying `payout` costs no extra storage read (+668 gas per settle,
   see `docs/measurements.md`). Getter indices 0–7 are unchanged and `payout` is index 8, so
   positional readers (`ch[4]`, `ch[5]`, `ch[6]`) keep working.
5. **Events:** `ChannelOpened`, `Settled` and `ChannelClosed` each gain a non-indexed `payout`.
   Their topic hashes change. The only off-chain decoder of `Settled` is `scripts/e2e_m1.py`, and
   its fallback ABI was updated.
6. **Where the consent comes from (until F3).** `scripts/m2_setup.py` uses
   `MERCHANT_OPEN_CONSENT` + `MERCHANT_ADDRESS` if they are set (signed elsewhere, so the key
   need not be on the PC). Otherwise it signs with `MERCHANT_PRIVATE_KEY`. F3 moves the merchant
   key off the device; producing consent then becomes a merchant-service job.
7. **Simulators are version-aware.** `experiments/costs.py` and `throughput.py` read `open()`'s
   arity from the compiled ABI. On-chain controls are keyed by contract version, and v3 has none
   until E1 records real transactions, so a v3 simulation is never "validated" against v2
   numbers. `throughput.py`'s single-signature baseline keeps the v2 interface.
8. **Not changed:** the `Voucher` struct and its typehash (spec B.3), the domain name/version
   (`MagisVoucher`/`1`; a new deployment address already separates v2 from v3 signatures), and
   `contracts/test/baseline/SingleSigChannel.sol`.
