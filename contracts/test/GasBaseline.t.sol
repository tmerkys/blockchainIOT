// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {PaymentChannel} from "../src/PaymentChannel.sol";
import {Voucher} from "../src/VoucherLib.sol";
import {ChannelTestBase} from "./ChannelTestBase.sol";

/// @notice Gas of each success path, isolated, for the v2 → v3 comparison (spec E1).
///
///         `forge test --gas-report` mixes reverting abuse-test calls into the same
///         min/avg/median and cannot serve as a baseline. This test runs one fixed
///         lifecycle and records each call with `snapshotGasLastCall`, which writes
///         `snapshots/PaymentChannel.json`. Run it with `--isolate` so every call is
///         its own transaction (cold storage, intrinsic cost) like on chain:
///
///             forge test --match-contract GasBaselineTest --isolate
///
///         The v2 result of this same scenario is kept in
///         `snapshots/PaymentChannel.v2.json` (taken before F1 changed the contract).
///
///         The scenario mirrors `experiments/costs.py` (the eth_simulateV1 lifecycle
///         behind the v2 cost table) so the two can be cross-checked: the gateway
///         sends every transaction AND funds the channels (so the refund target is
///         the warm tx sender), and the receiving account is already funded unless a
///         case says otherwise. In v2 the receiver was `merchant`; from v3 (F1) it is
///         `payout`. Only call arguments change between versions, never the scenario.
contract GasBaselineTest is ChannelTestBase {
    function test_gasLifecycle() public {
        vm.deal(gateway, 100 ether);
        vm.deal(payout, 1 wei); // costs.py: merchant_funded=True — the receiver

        // A: open_first, settle_first, settle x2, close_after_settles
        PaymentChannel c = new PaymentChannel();
        pc = c; // _sigs/_digest sign against `pc`'s domain
        address chA = _openAs(c, gateway, DEPOSIT, device, gateway, merchant, payout, merchantPk);
        vm.snapshotGasLastCall("PaymentChannel", "open_first");

        _settleAndSnap(chA, 1, 1 ether, false, "settle_first");
        _settleAndSnap(chA, 2, 2 ether, false, "settle_later");
        _settleAndSnap(chA, 3, 3 ether, false, "");
        _settleAndSnap(chA, 4, 4 ether, true, "close_after_settles");

        // B: open (later channel), close_only — the M4 shape: one transaction
        address chB = _openAs(c, gateway, DEPOSIT, device, gateway, merchant, payout, merchantPk);
        vm.snapshotGasLastCall("PaymentChannel", "open_later");
        _settleAndSnap(chB, 1, 1 ether, true, "close_only");

        // C: first settle paying a receiving account that has never held ETH
        //    (label kept from v2, where the receiver was the merchant)
        address freshPayout = makeAddr("payout-unfunded");
        address chC = _openAs(c, gateway, DEPOSIT, device, gateway, merchant, freshPayout, merchantPk);
        _settleAndSnap(chC, 1, 1 ether, false, "settle_first_newmerchant");
        assertEq(freshPayout.balance, 1 ether);
    }

    function _settleAndSnap(address channel, uint256 nonce, uint256 amount, bool isClose, string memory label)
        private
    {
        Voucher memory v = _voucherFor(channel, nonce, amount);
        (bytes memory d, bytes memory g, bytes memory m) = _sigs(v);
        vm.prank(gateway);
        if (isClose) pc.close(v, d, g, m);
        else pc.settle(v, d, g, m);
        if (bytes(label).length > 0) vm.snapshotGasLastCall("PaymentChannel", label);
    }
}
