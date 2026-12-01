"""Canonical EIP-712 Voucher struct, shared by device, gateway, and merchant.

Mirrors `contracts/src/VoucherLib.sol` field-for-field, including field order —
the order matters because it feeds the EIP-712 typed-data `types["Voucher"]`
list, which must match the Solidity typehash string exactly:

    Voucher(address channel,uint256 nonce,uint256 cumulativeAmount,bytes32 serviceRef,uint64 deadline)

The domain name/version below must match the `EIP712(name, version)` args
passed into VoucherLib's constructor by the concrete settlement contract
(currently "MagisVoucher" / "1", per contracts/test/VoucherLib.t.sol).
"""

from __future__ import annotations

from typing import Any

from eth_utils import is_address, to_checksum_address
from hexbytes import HexBytes
from pydantic import BaseModel, ConfigDict, field_validator

DOMAIN_NAME = "MagisVoucher"
DOMAIN_VERSION = "1"

UINT64_MAX = 2**64 - 1
UINT256_MAX = 2**256 - 1

VOUCHER_TYPES: dict[str, list[dict[str, str]]] = {
    "EIP712Domain": [
        {"name": "name", "type": "string"},
        {"name": "version", "type": "string"},
        {"name": "chainId", "type": "uint256"},
        {"name": "verifyingContract", "type": "address"},
    ],
    "Voucher": [
        {"name": "channel", "type": "address"},
        {"name": "nonce", "type": "uint256"},
        {"name": "cumulativeAmount", "type": "uint256"},
        {"name": "serviceRef", "type": "bytes32"},
        {"name": "deadline", "type": "uint64"},
    ],
}


class Voucher(BaseModel):
    """Mirrors the Solidity `Voucher` struct in VoucherLib.sol."""

    model_config = ConfigDict(frozen=True)

    channel: str
    nonce: int
    cumulativeAmount: int
    serviceRef: bytes
    deadline: int

    @field_validator("channel", mode="before")
    @classmethod
    def _checksum_channel(cls, v: Any) -> str:
        if not isinstance(v, str) or not is_address(v):
            raise ValueError(f"channel is not a valid address: {v!r}")
        return to_checksum_address(v)

    @field_validator("nonce", "cumulativeAmount")
    @classmethod
    def _validate_uint256(cls, v: int) -> int:
        if not (0 <= v <= UINT256_MAX):
            raise ValueError(f"value {v} out of uint256 range")
        return v

    @field_validator("deadline")
    @classmethod
    def _validate_uint64(cls, v: int) -> int:
        if not (0 <= v <= UINT64_MAX):
            raise ValueError(f"deadline {v} out of uint64 range")
        return v

    @field_validator("serviceRef", mode="before")
    @classmethod
    def _coerce_service_ref(cls, v: Any) -> bytes:
        if isinstance(v, str):
            v = HexBytes(v)
        if not isinstance(v, (bytes, bytearray)):
            raise TypeError(f"serviceRef must be bytes or a hex string, got {type(v)!r}")
        v = bytes(v)
        if len(v) != 32:
            raise ValueError(f"serviceRef must be exactly 32 bytes, got {len(v)}")
        return v

    def to_typed_data(self, *, chain_id: int, verifying_contract: str) -> dict[str, Any]:
        """Build the EIP-712 typed-data dict (domain + types + message).

        Passable directly as `full_message` to `Account.sign_typed_data` /
        `eth_account.messages.encode_typed_data`. `verifying_contract` is the
        settlement contract address (the one that calls `_hashTypedDataV4`),
        which is not necessarily the same address as `channel`.
        """
        if not is_address(verifying_contract):
            raise ValueError(f"verifying_contract is not a valid address: {verifying_contract!r}")

        return {
            "types": VOUCHER_TYPES,
            "primaryType": "Voucher",
            "domain": {
                "name": DOMAIN_NAME,
                "version": DOMAIN_VERSION,
                "chainId": chain_id,
                "verifyingContract": to_checksum_address(verifying_contract),
            },
            "message": {
                "channel": self.channel,
                "nonce": self.nonce,
                "cumulativeAmount": self.cumulativeAmount,
                "serviceRef": self.serviceRef,
                "deadline": self.deadline,
            },
        }


# --- OpenTerms: the merchant's consent to a channel (v3, F1) -----------------
#
# Mirrors `OPEN_TERMS_TYPEHASH` in contracts/src/VoucherLib.sol:
#
#     OpenTerms(address device,address gateway,address merchant,address payout,uint64 deadline)
#
# Same domain as vouchers, so chainId and verifyingContract are bound the same
# way. `PaymentChannel.open()` recovers this signature and requires it to be the
# merchant's: a funder cannot name its own address as `payout`. `open()` also
# rejects it after `deadline` (inclusive), so an old consent cannot be reused forever.

OPEN_TERMS_TYPES: dict[str, list[dict[str, str]]] = {
    "EIP712Domain": VOUCHER_TYPES["EIP712Domain"],
    "OpenTerms": [
        {"name": "device", "type": "address"},
        {"name": "gateway", "type": "address"},
        {"name": "merchant", "type": "address"},
        {"name": "payout", "type": "address"},
        {"name": "deadline", "type": "uint64"},
    ],
}

ZERO_ADDRESS = "0x" + "00" * 20


def open_terms_typed_data(
    *,
    device: str,
    gateway: str,
    merchant: str,
    payout: str,
    deadline: int,
    chain_id: int,
    verifying_contract: str,
) -> dict[str, Any]:
    """EIP-712 typed data for `open()`'s merchant consent."""
    parties = {"device": device, "gateway": gateway, "merchant": merchant, "payout": payout}
    for name, addr in parties.items():
        if not is_address(addr):
            raise ValueError(f"{name} is not a valid address: {addr!r}")
    if to_checksum_address(payout) == to_checksum_address(ZERO_ADDRESS):
        raise ValueError("payout must not be the zero address")
    if not is_address(verifying_contract):
        raise ValueError(f"verifying_contract is not a valid address: {verifying_contract!r}")
    if not 0 <= deadline <= UINT64_MAX:
        raise ValueError(f"deadline {deadline} out of uint64 range")

    return {
        "types": OPEN_TERMS_TYPES,
        "primaryType": "OpenTerms",
        "domain": {
            "name": DOMAIN_NAME,
            "version": DOMAIN_VERSION,
            "chainId": chain_id,
            "verifyingContract": to_checksum_address(verifying_contract),
        },
        "message": {**{k: to_checksum_address(v) for k, v in parties.items()}, "deadline": deadline},
    }


def sign_open_terms(
    merchant_key: Any,
    *,
    device: str,
    gateway: str,
    payout: str,
    deadline: int,
    chain_id: int,
    verifying_contract: str,
) -> HexBytes:
    """The merchant's 65-byte consent signature for `open()`.

    `merchant_key` is a private key or an eth_account LocalAccount; the merchant
    address in the terms is derived from it, so the signer and the named merchant
    cannot disagree.
    """
    from eth_account import Account  # local: keep the module importable without it

    account = merchant_key if hasattr(merchant_key, "sign_typed_data") else Account.from_key(merchant_key)
    typed = open_terms_typed_data(
        device=device,
        gateway=gateway,
        merchant=account.address,
        payout=payout,
        deadline=deadline,
        chain_id=chain_id,
        verifying_contract=verifying_contract,
    )
    return HexBytes(account.sign_typed_data(full_message=typed).signature)


# --- SettlementReceipt: the gateway's signed answer (v3, F5) ----------------------
#
#     SettlementReceipt(address channel,uint256 nonce,uint256 cumulativeAmount,
#                       bytes32 txHash,uint256 chainId)
#
# Signed by the gateway's key under the same EIP-712 domain as vouchers (a different
# typehash, so a receipt signature can never pass as a voucher signature). txHash is
# zero for a voucher accepted on the hold path (no transaction). The device checks
# the signer against the gateway address pinned in its own config, so a third party
# on the network cannot forge "settled". It does NOT protect against the gateway
# itself lying; scripts/verify_onchain.py is the independent check for that.

RECEIPT_TYPES: dict[str, list[dict[str, str]]] = {
    "EIP712Domain": VOUCHER_TYPES["EIP712Domain"],
    "SettlementReceipt": [
        {"name": "channel", "type": "address"},
        {"name": "nonce", "type": "uint256"},
        {"name": "cumulativeAmount", "type": "uint256"},
        {"name": "txHash", "type": "bytes32"},
        {"name": "chainId", "type": "uint256"},
    ],
}

ZERO_TX_HASH = "0x" + "00" * 32


def receipt_typed_data(
    *, channel: str, nonce: int, cumulative_amount: int, tx_hash: str | bytes | None,
    chain_id: int, verifying_contract: str,
) -> dict[str, Any]:
    tx = HexBytes(tx_hash or ZERO_TX_HASH)
    if len(tx) != 32:
        raise ValueError("txHash must be 32 bytes")
    return {
        "types": RECEIPT_TYPES,
        "primaryType": "SettlementReceipt",
        "domain": {
            "name": DOMAIN_NAME, "version": DOMAIN_VERSION, "chainId": chain_id,
            "verifyingContract": to_checksum_address(verifying_contract),
        },
        "message": {
            "channel": to_checksum_address(channel), "nonce": int(nonce),
            "cumulativeAmount": int(cumulative_amount), "txHash": bytes(tx), "chainId": int(chain_id),
        },
    }


# --- v3.1 G2: the sensor's signature over a reading (sensor_data, seller-first) ----------

SENSOR_READING_TYPES: dict[str, list[dict[str, str]]] = {
    "EIP712Domain": VOUCHER_TYPES["EIP712Domain"],
    "SensorReading": [
        {"name": "channel", "type": "address"},
        {"name": "towerId", "type": "bytes32"},
        {"name": "sessionId", "type": "string"},
        {"name": "cumulativeReadings", "type": "uint256"},
        {"name": "readingHash", "type": "bytes32"},
        {"name": "timestamp", "type": "uint64"},
    ],
}
"""Own typehash, same domain as vouchers: a reading signature can never pass as a voucher
or receipt signature. `towerId` is keccak256(utf8(towerId)) (shared/profiles.tower_id_hash);
`channel` binds the reading to the buyer's channel, so an offer cannot be resold to another."""


def sensor_reading_typed_data(
    *, channel: str, tower_id: str, session_id: str, cumulative_readings: int, reading_hash: str | bytes,
    timestamp: int, chain_id: int, verifying_contract: str,
) -> dict[str, Any]:
    from eth_utils import keccak

    rh = HexBytes(reading_hash)
    if len(rh) != 32:
        raise ValueError("readingHash must be 32 bytes")
    if not tower_id:
        raise ValueError("towerId must be a non-empty string")
    return {
        "types": SENSOR_READING_TYPES,
        "primaryType": "SensorReading",
        "domain": {"name": DOMAIN_NAME, "version": DOMAIN_VERSION, "chainId": chain_id,
                   "verifyingContract": to_checksum_address(verifying_contract)},
        "message": {"channel": to_checksum_address(channel), "towerId": keccak(tower_id.encode("utf-8")),
                    "sessionId": session_id, "cumulativeReadings": int(cumulative_readings),
                    "readingHash": bytes(rh), "timestamp": int(timestamp)},
    }


def sign_sensor_reading(account: Any, **fields: Any) -> HexBytes:
    return HexBytes(account.sign_typed_data(full_message=sensor_reading_typed_data(**fields)).signature)


def recover_sensor_reading_signer(signature: str | bytes, **fields: Any) -> str:
    from eth_account import Account
    from eth_account.messages import encode_typed_data

    return Account.recover_message(encode_typed_data(full_message=sensor_reading_typed_data(**fields)),
                                   signature=HexBytes(signature))


def sign_receipt(account: Any, **fields: Any) -> HexBytes:
    return HexBytes(account.sign_typed_data(full_message=receipt_typed_data(**fields)).signature)


def recover_receipt_signer(signature: str | bytes, **fields: Any) -> str:
    from eth_account import Account
    from eth_account.messages import encode_typed_data

    return Account.recover_message(encode_typed_data(full_message=receipt_typed_data(**fields)),
                                   signature=HexBytes(signature))
