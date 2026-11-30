# AI mistakes log (thesis Appendix 11)

Every mistake made by an AI assistant that we find during the v3 work: what happened, how it
was caught, and its effect. "Source" says where the mistake came from. Entries for the spec
record where it disagrees with the repository; the author decides whether those count as AI
mistakes.

| # | Date | Source | What was wrong | How it was caught | Effect / fix |
|---|---|---|---|---|---|
| 0 | before v3 | earlier AI-written script (reported by the author) | A script printed the merchant private key to the terminal. | Author noticed. | Rule 4 of the v3 spec. `scripts/m2_setup.py` deliberately does not echo keys (comment at its Pi-instructions step). |
| 1 | 2026-11-30 | `docs/prototype_v3_spec.md` F0 | Labels the settle reference gas as "77,217 on Base / 77,229 on Ethereum". In the repo the values are per run, not per chain: 77,229 appears for Ethereum mainnet (`experiments/analysis/costs_2026-10-14.csv`), for Base mainnet (`docs/measurements.md`, throughput section) and for simulated Base Sepolia (`docs/measurements.md`, cost controls); 77,217 is a simulated Base Sepolia control. Differences are calldata noise (≤ 61 gas). | F0 check of spec assumptions against the repo. | Negligible in cost (author: "thousandths of a penny"). E1 uses the Foundry isolated baseline (`contracts/snapshots/PaymentChannel.v2.json`) instead of these labels. |
| 2 | 2026-11-30 | `docs/prototype_v3_spec.md` F3 | Says "turn `merchant/signer.py` into a FastAPI service". The file and folder do not exist. It appears only in the CLAUDE.md planned layout. The countersigning is one function copied three times: `device/run_tick.py`, `scripts/e2e_m1.py` (and the deleted `demo/device_flow.py`). | F0 check. | F3 creates `merchant/` new instead of converting it. |
| 3 | 2026-11-30 | Claude Code (this session), F0 | The first gas-baseline test used a different scenario than the v2 cost simulation (funder ≠ tx sender, merchant account empty). `close_only` came out +2,512 gas and `settle_first` +25,000 versus the v2 numbers. | Compared against `experiments/costs.py` controls. 2,500 = cold − warm account access and 25,000 = new-account cost pointed to the cause. | Test rewritten to mirror `costs.py`; all calls now within 24 gas. No wrong number was recorded. |
| 4 | 2026-11-30 | Claude Code (this session), F1 | A shell command started with a stray `cat > /tmp/x`, which waited on stdin and hung for 120 s. | Timeout. | Task stopped; checked that no file was modified; stray empty file removed. No effect on code or data. |