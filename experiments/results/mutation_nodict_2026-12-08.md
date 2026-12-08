# Mutation check: invariant suite (contracts/test/invariant)

- date_utc: 2026-12-08T22:44:42Z
- commit: 80ed26e3bd4206f5f3d43d4e113abfa951a0c6ba (working tree has uncommitted changes)
- forge: forge Version: 1.8.1 | Commit SHA: 982849d3140c01fd3b72905759581a132df7aa98 | Build Timestamp: 2026-08-28T17:48:03.905115800Z (1787939283) | Build Profile: dist
- campaign: default (fast) profile, 256 runs x depth 50, invariant tests only, fuzz seed 0x5eed2026, fuzz dictionary_weight 0
- os: Windows 10
- method: each mutant is one textual replacement in a temporary copy of contracts/ (contracts/src is never written); script `scripts/mutation_check.py`
- contracts/src sha256 before 5537be5a0f41fbcf..., after 5537be5a0f41fbcf... (unchanged)

Baseline (unmodified copy): PASS, runs 256, calls 12800, reverts 0, 24 s

**Detected by at least one of I1–I6: 9 of 9 mutants.**

Combined campaign (all six invariants and afterInvariant checked together, as in the paper run).

| Mutant | Change | Expected | Detected | Broken invariants | afterInvariant | Failing sequence (original / shrunk calls) | Reason | Time |
|---|---|---|---|---|---|---|---|---|
| M1 | gateway signature check removed | I3 | yes | I3 | ok | I3 1 / 1 | close accepted without authorisation, kind 1, sigOk 101: 1 != 0 | 33 s |
| M2 | merchant signature check removed | I3 | yes | I3 | ok | I3 32 / 1 | close accepted without authorisation, kind 1, sigOk 110: 1 != 0 | 22 s |
| M3 | device signature check removed | I3 | yes | I3 | ok | I3 1 / 1 | close accepted without authorisation, kind 1, sigOk 011: 1 != 0 | 33 s |
| M4 | settle() pays merchant instead of payout | I2 | yes | I2 | ok | I2 6 / 1 | I2: value reached an unexpected address: 1 != 0 | 20 s |
| M5 | cumulativeAmount <= deposit check removed | I1/I6 | yes | I3, I6 | failed | I3 16 / 1; I6 16 / 1 | settle accepted without authorisation, kind 1, sigOk 111: 1 != 0 | 15 s |
| M6 | v.nonce > ch.nonce check removed | I4 (and/or I3) | yes | I3, I4 | ok | I3 4 / 1; I4 13 / 2 | settle accepted without authorisation, kind 1, sigOk 111: 1 != 0 | 37 s |
| M7 | close() refunds msg.sender instead of funder | I2 | yes | I2 | ok | I2 9 / 1 | I2: value reached an unexpected address: 1 != 0 | 20 s |
| M8 | close() does not set closed = true | I5 (and/or I1) | yes | I3, I5, I6 | failed | I3 26 / 8; I5 26 / 8; I6 26 / 8 | closed channel changed: 1 != 0 | 123 s |
| M9 | open() does not check the merchant consent | I3 | yes | I1, I3 | ok | I1 2 / 1; I3 2 / 1 | I1: contract balance: 16658548570334035836 != 11000000000000000000 | 19 s |

Sequence lengths are forge's: *original* is the number of handler calls in the failing run up to the
violation, *shrunk* the length after forge's shrinker. Each campaign stops checking an invariant once
it has broken, so the other broken invariants are listed with their own sequences.
