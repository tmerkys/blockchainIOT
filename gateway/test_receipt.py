"""v3 F5: the gateway's signed response, end to end: gateway signs -> device verifies."""

import sys
import time
from pathlib import Path

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from hexbytes import HexBytes

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from receipt import (  # noqa: E402
    INVALID,
    MISSING,
    VERIFIED,
    check_pinned_against_channel,
    pinned_gateway,
    verify_receipt,
)
from run_batch import STATUS_OK, STATUS_UNCONFIRMED, ReceiptGuard  # noqa: E402
from shared.voucher import ZERO_TX_HASH, Voucher, sign_receipt  # noqa: E402

CHAIN_ID = 84532
CONTRACT = "0x00000000000000000000000000000000000000cD"
CHANNEL = "0x00000000000000000000000000000000000000AB"
DEVICE, GATEWAY, MERCHANT, STRANGER = (Account.create() for _ in range(4))


def _voucher(nonce=1, amount=1_000):
    return Voucher(channel=CHANNEL, nonce=nonce, cumulativeAmount=amount,
                   serviceRef=b"\x11" * 32, deadline=int(time.time()) + 300)


def _sig(account, v):
    msg = encode_typed_data(full_message=v.to_typed_data(chain_id=CHAIN_ID, verifying_contract=CONTRACT))
    return HexBytes(Account.sign_message(msg, account.key).signature)


@pytest.fixture
def relayer():
    return Relayer(config=RelayerConfig(chain_id=CHAIN_ID, payment_channel=CONTRACT,
                                        gateway_private_key=GATEWAY.key.hex(), device_address=DEVICE.address,
                                        merchant_address=MERCHANT.address))


def _check(payload, v, gateway=None):
    return verify_receipt(payload, v, gateway=gateway or GATEWAY.address, chain_id=CHAIN_ID,
                          verifying_contract=CONTRACT)


def _settled(relayer, v, tx="0x" + "ab" * 32):
    """A successful settlement, without a chain: _submit is replaced by 'mined OK'."""
    def ok(tx_dict, result):
        result.submitted, result.txHash, result.reason = True, tx, None
        return result

    relayer._submit = ok
    return relayer.relay(v, _sig(DEVICE, v), _sig(MERCHANT, v)).model_dump()


# --- the gateway signs what it asserts ---------------------------------------------------------


def test_held_voucher_gets_a_receipt_with_zero_txhash(relayer):
    v = _voucher()
    out = relayer.relay(v, _sig(DEVICE, v), hold=True).model_dump()
    assert out["receipt"]["txHash"] == ZERO_TX_HASH
    assert _check(out, v).status == VERIFIED


def test_successful_settlement_gets_a_receipt_naming_its_tx(relayer):
    v = _voucher()
    out = _settled(relayer, v)
    assert out["receipt"]["txHash"] == out["txHash"] and out["receiptSignMs"] >= 0
    assert _check(out, v).status == VERIFIED


def test_reverted_or_calldata_only_results_get_no_receipt(relayer):
    v = _voucher()
    out = relayer.relay(v, _sig(DEVICE, v), _sig(MERCHANT, v)).model_dump()  # submit off: calldata only
    assert out["receipt"] is None and _check(out, v).status == MISSING

    def reverted(tx_dict, result):
        result.submitted, result.txHash, result.reason = True, "0x" + "cd" * 32, "settle() reverted"
        return result

    relayer._submit = reverted
    out = relayer.relay(v, _sig(DEVICE, v), _sig(MERCHANT, v)).model_dump()
    assert out["receipt"] is None and _check(out, v).status == MISSING


# --- the device detects forgeries (spec F5 tests) -------------------------------------------------


def test_forged_response_signed_by_another_key_is_detected(relayer):
    """Spec test: a third party forges 'settled' and signs it with its own key."""
    v = _voucher()
    out = _settled(relayer, v)
    r = out["receipt"]
    out["receiptSig"] = sign_receipt(STRANGER, channel=r["channel"], nonce=r["nonce"],
                                     cumulative_amount=r["cumulativeAmount"], tx_hash=r["txHash"],
                                     chain_id=r["chainId"], verifying_contract=CONTRACT).to_0x_hex()
    check = _check(out, v)
    assert check.status == INVALID and "not the pinned gateway" in check.reason


def test_response_for_a_different_nonce_is_detected(relayer):
    """Spec test: a genuine, gateway-signed receipt — but for another voucher (nonce)."""
    v_old, v_new = _voucher(nonce=1, amount=1_000), _voucher(nonce=2, amount=2_000)
    old = _settled(relayer, v_old)  # a real receipt for nonce 1, replayed as the answer to nonce 2
    check = _check(old, v_new)
    assert check.status == INVALID and "nonce" in check.reason


def test_tampering_with_a_signed_receipt_is_detected(relayer):
    v = _voucher()
    out = _settled(relayer, v)
    out["receipt"] = {**out["receipt"], "txHash": "0x" + "ee" * 32}
    out["txHash"] = "0x" + "ee" * 32  # the forger rewrites both, but cannot re-sign
    assert _check(out, v).status == INVALID


def test_response_whose_txhash_differs_from_the_receipt_is_detected(relayer):
    v = _voucher()
    out = _settled(relayer, v)
    out["txHash"] = "0x" + "99" * 32
    assert _check(out, v).status == INVALID


def test_receipt_for_another_chain_or_amount_is_detected(relayer):
    v = _voucher()
    out = _settled(relayer, v)
    assert verify_receipt(out, v, gateway=GATEWAY.address, chain_id=1, verifying_contract=CONTRACT).status == INVALID
    assert _check(out, _voucher(amount=1_001)).status == INVALID


# --- pinning and the run status -------------------------------------------------------------


def test_gateway_address_must_be_pinned_in_the_device_config():
    with pytest.raises(SystemExit, match="GATEWAY_ADDRESS"):
        pinned_gateway({})
    assert pinned_gateway({"GATEWAY_ADDRESS": GATEWAY.address.lower()}) == GATEWAY.address
    with pytest.raises(SystemExit, match="pinned"):
        check_pinned_against_channel(GATEWAY.address, {"gateway": STRANGER.address})


def test_an_ok_run_with_an_invalid_receipt_becomes_unconfirmed(relayer):
    class Cfg:
        chain_id, verifying_contract = CHAIN_ID, CONTRACT

    class Signed:
        def __init__(self, v):
            self.voucher = v

    guard = ReceiptGuard({"GATEWAY_ADDRESS": GATEWAY.address}, Cfg(), {"gateway": GATEWAY.address})
    v = _voucher()
    out = _settled(relayer, v)
    assert guard.check(out, Signed(v), STATUS_OK)[0] == STATUS_OK
    out["receiptSig"] = "0x" + "00" * 65
    status, rc = guard.check(out, Signed(v), STATUS_OK)
    assert status == STATUS_UNCONFIRMED and rc.status == INVALID and rc.ms >= 0


# --- E2 ablation switch: receipts off means NO signing and NO verification ---------------


def test_receipts_off_means_no_signing_at_the_gateway():
    r = Relayer(config=RelayerConfig(chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=GATEWAY.key.hex(),
                                     device_address=DEVICE.address, merchant_address=MERCHANT.address, receipts=False))
    calls = []
    import gateway.relayer as gr

    real = gr.sign_receipt
    gr.sign_receipt = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
    try:
        v = _voucher()
        held = r.relay(v, _sig(DEVICE, v), hold=True).model_dump()
        settled = _settled(r, _voucher(nonce=2, amount=2_000))
    finally:
        gr.sign_receipt = real
    assert calls == []
    for out in (held, settled):
        assert out["receipt"] is None and out["receiptSig"] is None and out["receiptSignMs"] is None


def test_receipts_off_means_no_verification_on_the_device(monkeypatch):
    import receipt as rmod

    class Cfg:
        chain_id, verifying_contract = CHAIN_ID, CONTRACT

    called = []
    monkeypatch.setattr(rmod, "verify_receipt", lambda *a, **k: called.append(1))
    guard = ReceiptGuard({"GATEWAY_ADDRESS": GATEWAY.address, "VERIFY_RECEIPTS": "0"}, Cfg(), {"gateway": GATEWAY.address})
    status, rc = guard.check({"receipt": None}, object(), STATUS_OK)
    assert (status, rc.status, rc.ms, called) == (STATUS_OK, "off", None, [])


def test_gateway_receipts_env_switch():
    assert RelayerConfig.from_env({"GATEWAY_MERCHANT_MODE": "device_supplied"}).receipts is True
    assert RelayerConfig.from_env({"GATEWAY_MERCHANT_MODE": "device_supplied", "GATEWAY_RECEIPTS": "0"}).receipts is False
