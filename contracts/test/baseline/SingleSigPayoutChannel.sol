// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {VoucherLib, Voucher} from "../../src/VoucherLib.sol";

/// @title SingleSigPayoutChannel — measurement baseline for the v3 contract, NOT a deployable design
/// @notice v3 `PaymentChannel` (separate `payout`, merchant consent in `open()`) with the 3-of-3
///         removed: `settle()` and `close()` check the device's signature only. Everything else —
///         storage layout, open() with consent, voucher, EIP-712 domain, checks, events, transfers,
///         refund — is kept identical, so the gas difference between the two is the cost of the two
///         extra signatures and nothing else. v3.1 P4 (`experiments/p4_costs.py`), simulation only.
///         It lives under test/ so it can never be mistaken for, or deployed as, the contract under
///         study. `contracts/test/baseline/SingleSigChannel.sol` is the v2-interface baseline and is
///         unchanged.
contract SingleSigPayoutChannel is VoucherLib {
    using ECDSA for bytes32;

    struct Channel {
        address device;
        address gateway;
        address merchant;
        address funder;
        uint256 deposit;
        uint256 paid;
        uint256 nonce;
        bool closed;
        address payout;
    }

    mapping(address => Channel) public channels;
    uint256 private _channelIndex;

    event ChannelOpened(
        address indexed channel,
        address indexed device,
        address gateway,
        address merchant,
        uint256 deposit,
        address payout
    );

    event Settled(
        address indexed channel,
        bytes32 indexed serviceRef,
        uint256 nonce,
        uint256 cumulativeAmount,
        uint256 delta,
        address payout
    );

    event ChannelClosed(address indexed channel, uint256 paidTotal, uint256 refunded, address payout);

    constructor() VoucherLib("MagisVoucher", "1") {}

    function open(
        address device,
        address gateway,
        address merchant,
        address payout,
        uint64 consentDeadline,
        bytes calldata merchantConsent
    ) external payable returns (address channel) {
        require(device != address(0) && gateway != address(0) && merchant != address(0), "zero signer");
        require(payout != address(0), "zero payout");
        require(msg.value > 0, "empty deposit");
        require(block.timestamp <= consentDeadline, "consent expired");

        bytes32 terms = _hashTypedDataV4(_hashOpenTerms(device, gateway, merchant, payout, consentDeadline));
        require(terms.recoverCalldata(merchantConsent) == merchant, "bad merchant consent");

        channel = address(uint160(uint256(keccak256(abi.encode(device, gateway, merchant, _channelIndex++)))));

        channels[channel] = Channel({
            device: device,
            gateway: gateway,
            merchant: merchant,
            funder: msg.sender,
            deposit: msg.value,
            paid: 0,
            nonce: 0,
            closed: false,
            payout: payout
        });

        emit ChannelOpened(channel, device, gateway, merchant, msg.value, payout);
    }

    function settle(Voucher calldata v, bytes calldata sigDevice) external {
        Channel storage ch = channels[v.channel];
        uint256 delta = _applyVoucher(ch, v, sigDevice);

        (bool ok,) = ch.payout.call{value: delta}("");
        require(ok, "payout transfer failed");
    }

    function close(Voucher calldata v, bytes calldata sigDevice) external {
        Channel storage ch = channels[v.channel];
        uint256 delta = _applyVoucher(ch, v, sigDevice);

        uint256 refund = ch.deposit - ch.paid;
        address payout = ch.payout;
        address funder = ch.funder;
        ch.closed = true;

        emit ChannelClosed(v.channel, ch.paid, refund, payout);

        (bool paidOk,) = payout.call{value: delta}("");
        require(paidOk, "payout transfer failed");

        if (refund > 0) {
            (bool refundOk,) = funder.call{value: refund}("");
            require(refundOk, "refund failed");
        }
    }

    function _applyVoucher(Channel storage ch, Voucher calldata v, bytes calldata sigDevice)
        private
        returns (uint256 delta)
    {
        require(ch.device != address(0), "unknown channel");
        require(!ch.closed, "channel closed");
        require(block.timestamp <= v.deadline, "expired");

        bytes32 digest = _hashTypedDataV4(_hashVoucher(v));
        require(digest.recoverCalldata(sigDevice) == ch.device, "bad device sig");

        require(v.cumulativeAmount > ch.paid, "not monotonic");
        require(v.nonce > ch.nonce, "stale nonce");
        require(v.cumulativeAmount <= ch.deposit, "exceeds deposit");

        delta = v.cumulativeAmount - ch.paid;
        ch.paid = v.cumulativeAmount;
        ch.nonce = v.nonce;

        emit Settled(v.channel, v.serviceRef, v.nonce, v.cumulativeAmount, delta, ch.payout);
    }
}
