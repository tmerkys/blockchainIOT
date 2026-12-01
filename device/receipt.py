"""Device-side check of the gateway's signed response (v3 F5).

The gateway signs SettlementReceipt(channel, nonce, cumulativeAmount, txHash, chainId)
with its key. The device accepts a tick as confirmed only if:

* the signer is the gateway address PINNED in the device's own config
  (`GATEWAY_ADDRESS`), never an address taken from the response itself;
* channel, nonce and cumulativeAmount equal the voucher the device sent, and chainId
  its own chain;
* txHash equals the txHash the response reports (zero for a held voucher).

Otherwise the tick is unconfirmed and logged. What this protects against: a third
party on the network forging "settled". What it does not: the gateway itself lying
(it holds the key); `scripts/verify_onchain.py` checks that independently.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from voucher import ZERO_TX_HASH, recover_receipt_signer

log = logging.getLogger(__name__)

VERIFIED = "verified"
INVALID = "invalid"
MISSING = "missing"
OFF = "off"  # E2 ablation (VERIFY_RECEIPTS=0): not verified, nothing timed


def verification_enabled(env: dict[str, str]) -> bool:
    """VERIFY_RECEIPTS=0 is the E2 ablation switch (V1/V2); default on (V3 and every real run)."""
    return (env.get("VERIFY_RECEIPTS") or "1").strip().lower() not in ("0", "false", "no", "off")


@dataclass(frozen=True)
class ReceiptCheck:
    status: str  # verified | invalid | missing | off
    ms: float | None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == VERIFIED


def pinned_gateway(env: dict[str, str]) -> str:
    """The gateway address from the device's own config (set at provisioning)."""
    from eth_utils import is_address, to_checksum_address

    raw = (env.get("GATEWAY_ADDRESS") or "").strip()
    if not raw or not is_address(raw) or len(raw.removeprefix("0x")) != 40:
        raise SystemExit(
            "v3 F5: GATEWAY_ADDRESS (the gateway's signing address, printed by scripts/m2_setup.py) "
            "must be set in the device .env: the device verifies the gateway's signed receipts against it"
        )
    return to_checksum_address(raw)


def check_pinned_against_channel(pinned: str, state: dict[str, Any]) -> None:
    """Startup cross-check: the channel's registered gateway must be the pinned one."""
    if str(state.get("gateway", "")).lower() != pinned.lower():
        raise SystemExit(f"channel's gateway {state.get('gateway')} != pinned GATEWAY_ADDRESS {pinned}")


def verify_receipt(payload: dict[str, Any], voucher: Any, *, gateway: str, chain_id: int,
                   verifying_contract: str) -> ReceiptCheck:
    started = time.perf_counter()

    def done(status: str, reason: str | None = None) -> ReceiptCheck:
        ms = round((time.perf_counter() - started) * 1000, 3)
        if status != VERIFIED:
            log.warning("receipt %s for nonce %s: %s", status, getattr(voucher, "nonce", "?"), reason)
        return ReceiptCheck(status, ms, reason)

    receipt, sig = payload.get("receipt"), payload.get("receiptSig")
    if not receipt or not sig:
        return done(MISSING, "no signed receipt in the response")
    try:
        expected_tx = (payload.get("txHash") or ZERO_TX_HASH).lower()
        mismatch = [
            name for name, got, want in (
                ("channel", str(receipt["channel"]).lower(), str(voucher.channel).lower()),
                ("nonce", int(receipt["nonce"]), int(voucher.nonce)),
                ("cumulativeAmount", int(receipt["cumulativeAmount"]), int(voucher.cumulativeAmount)),
                ("chainId", int(receipt["chainId"]), int(chain_id)),
                ("txHash", str(receipt["txHash"]).lower(), expected_tx),
            ) if got != want
        ]
        if mismatch:
            return done(INVALID, f"receipt does not match what was sent: {', '.join(mismatch)}")
        signer = recover_receipt_signer(
            sig, channel=receipt["channel"], nonce=int(receipt["nonce"]),
            cumulative_amount=int(receipt["cumulativeAmount"]), tx_hash=receipt["txHash"],
            chain_id=int(receipt["chainId"]), verifying_contract=verifying_contract,
        )
    except Exception as exc:  # noqa: BLE001 — malformed receipt = not confirmed
        return done(INVALID, f"malformed receipt: {type(exc).__name__}")
    if signer.lower() != gateway.lower():
        return done(INVALID, f"signed by {signer}, not the pinned gateway {gateway}")
    return done(VERIFIED)
