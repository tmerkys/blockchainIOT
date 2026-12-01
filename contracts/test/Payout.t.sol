// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";
import {PaymentChannel} from "../src/PaymentChannel.sol";
import {Voucher} from "../src/VoucherLib.sol";
import {ChannelTestBase} from "./ChannelTestBase.sol";

/// @notice v3 F1: funds go to a fixed `payout` address, separate from the merchant's
///         signing key, and the merchant must consent to it when the channel opens.
///
///         The threat this closes (spec B.2.1): in v2 the device and merchant keys sat
///         on the same Pi and funds went to the merchant key's own address, so a
///         stolen Pi could sign — and receive — the whole deposit.
contract PayoutTest is ChannelTestBase {
    event Settled(
        address indexed channel,
        bytes32 indexed serviceRef,
        uint256 nonce,
        uint256 cumulativeAmount,
        uint256 delta,
        address payout
    );
    event ChannelOpened(
        address indexed channel,
        address indexed device,
        address gateway,
        address merchant,
        uint256 deposit,
        address payout
    );

    function _payoutOf(address channel) internal view returns (address p) {
        (,,,,,,,, p) = pc.channels(channel);
    }

    // ------------------------------------------------------- 1. settle → payout

    function test_settlePaysPayoutNotMerchant() public {
        uint256 merchantBefore = merchant.balance;

        _settle(_voucher(1, 1 ether));

        assertEq(payout.balance, 1 ether, "payout receives the delta");
        assertEq(merchant.balance, merchantBefore, "merchant signing address receives nothing");
    }

    function test_settleEmitsPayout() public {
        Voucher memory v = _voucher(1, 1 ether);
        (bytes memory d, bytes memory g, bytes memory m) = _sigs(v);

        vm.expectEmit(true, true, true, true, address(pc));
        emit Settled(channelId, v.serviceRef, 1, 1 ether, 1 ether, payout);
        vm.prank(gateway);
        pc.settle(v, d, g, m);
    }

    // ------------------------------------------------------- 2. close → payout + refund

    function test_closePaysPayoutAndRefundsFunder() public {
        uint256 merchantBefore = merchant.balance;
        uint256 funderBefore = funder.balance;
        Voucher memory v = _voucher(1, 3 ether);
        (bytes memory d, bytes memory g, bytes memory m) = _sigs(v);

        vm.prank(gateway);
        pc.close(v, d, g, m);

        assertEq(payout.balance, 3 ether, "final amount to payout");
        assertEq(funder.balance, funderBefore + DEPOSIT - 3 ether, "remainder to funder");
        assertEq(merchant.balance, merchantBefore, "merchant signing address receives nothing");
        assertEq(address(pc).balance, 0);
    }

    // ------------------------------------------------------- 3. payout = 0

    function test_openWithZeroPayoutReverts() public {
        bytes memory consent = _consent(pc, device, gateway, merchant, address(0), merchantPk);
        vm.prank(funder);
        vm.expectRevert(bytes("zero payout"));
        pc.open{value: 1 ether}(device, gateway, merchant, address(0), _consentDeadline(), consent);
    }

    // ------------------------------------------------------- 4. merchant consent

    function test_openRecordsConsentedPayout() public {
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, merchantPk);
        vm.expectEmit(false, true, false, false, address(pc)); // channel id not known up front
        emit ChannelOpened(address(0), device, gateway, merchant, 1 ether, payout);
        vm.prank(funder);
        address ch = pc.open{value: 1 ether}(device, gateway, merchant, payout, _consentDeadline(), consent);
        assertEq(_payoutOf(ch), payout);
    }

    /// @dev The threat F1 names: the funder sets payout to itself. The merchant
    ///      signed terms with a different payout, so the consent does not verify.
    function test_funderCannotSubstituteItsOwnPayout() public {
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, merchantPk);
        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(device, gateway, merchant, funder, _consentDeadline(), consent);
    }

    function test_consentSignedByNonMerchantReverts() public {
        // The funder (here: the attacker key) signs "consent" for its own payout.
        bytes memory consent = _consent(pc, device, gateway, merchant, attacker, attackerPk);
        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(device, gateway, merchant, attacker, _consentDeadline(), consent);
    }

    function test_emptyConsentReverts() public {
        vm.prank(funder);
        vm.expectRevert(); // OZ ECDSA: invalid signature length
        pc.open{value: 1 ether}(device, gateway, merchant, payout, _consentDeadline(), "");
    }

    /// @dev Consent is bound to the participants too, not only the payout: terms
    ///      signed for one device cannot open a channel for another.
    function test_consentForOtherParticipantsReverts() public {
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, merchantPk);
        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(attacker, gateway, merchant, payout, _consentDeadline(), consent);
    }

    /// @dev chainId and verifyingContract are bound via the EIP-712 domain.
    function test_consentFromAnotherChainReverts() public {
        (, string memory name, string memory version,,,,) = pc.eip712Domain();
        bytes32 domain = keccak256(
            abi.encode(
                keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"),
                keccak256(bytes(name)),
                keccak256(bytes(version)),
                block.chainid + 1,
                address(pc)
            )
        );
        bytes32 digest = MessageHashUtils.toTypedDataHash(
            domain, keccak256(abi.encode(OPEN_TERMS_TYPEHASH, device, gateway, merchant, payout, _consentDeadline()))
        );
        bytes memory consent = _signDigest(merchantPk, digest);

        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(device, gateway, merchant, payout, _consentDeadline(), consent);
    }

    function test_consentForAnotherDeploymentReverts() public {
        PaymentChannel other = new PaymentChannel();
        bytes memory consent = _consent(other, device, gateway, merchant, payout, merchantPk);
        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(device, gateway, merchant, payout, _consentDeadline(), consent);
    }

    // ------------------------------------------------------- 4b. consent expiry

    /// @dev A consent past its deadline cannot open a channel, even with every
    ///      other term exactly as the merchant signed it.
    function test_expiredConsentReverts() public {
        uint64 deadline = _consentDeadline();
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, deadline, merchantPk);
        vm.warp(uint256(deadline) + 1);
        vm.prank(funder);
        vm.expectRevert(bytes("consent expired"));
        pc.open{value: 1 ether}(device, gateway, merchant, payout, deadline, consent);
    }

    /// @dev Valid up to and including the deadline second (same rule as vouchers).
    function test_consentValidAtExactDeadline() public {
        uint64 deadline = _consentDeadline();
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, deadline, merchantPk);
        vm.warp(deadline);
        vm.prank(funder);
        address ch = pc.open{value: 1 ether}(device, gateway, merchant, payout, deadline, consent);
        assertEq(_payoutOf(ch), payout);
    }

    /// @dev The deadline is signed: a funder holding an expired consent cannot
    ///      revive it by passing a later deadline.
    function test_extendingTheDeadlineBreaksTheConsent() public {
        uint64 deadline = _consentDeadline();
        bytes memory consent = _consent(pc, device, gateway, merchant, payout, deadline, merchantPk);
        vm.warp(uint256(deadline) + 1);
        uint64 extended = uint64(block.timestamp + 1 days);
        vm.prank(funder);
        vm.expectRevert(bytes("bad merchant consent"));
        pc.open{value: 1 ether}(device, gateway, merchant, payout, extended, consent);
    }

    // ------------------------------------------------------- 5. payout is immutable

    /// @dev The compiled ABI has exactly these functions; none of them takes a
    ///      channel id plus an address to store. A setter added later fails here.
    function test_noFunctionCanChangePayout() public view {
        string memory art = vm.readFile("out/PaymentChannel.sol/PaymentChannel.json");
        string[] memory fns = vm.parseJsonKeys(art, ".methodIdentifiers");
        assertEq(fns.length, 5, "unexpected function in the ABI");
        for (uint256 i = 0; i < fns.length; i++) {
            bytes32 h = keccak256(bytes(fns[i]));
            bool known = h == keccak256("channels(address)") || h == keccak256("eip712Domain()")
                || h == keccak256("open(address,address,address,address,uint64,bytes)")
                || h == keccak256("settle((address,uint256,uint256,bytes32,uint64),bytes,bytes,bytes)")
                || h == keccak256("close((address,uint256,uint256,bytes32,uint64),bytes,bytes,bytes)");
            assertTrue(known, fns[i]);
        }
    }

    /// @dev And no unknown selector reaches anything: there is no fallback.
    function test_setterCallReverts() public {
        vm.prank(merchant);
        (bool ok,) = address(pc).call(abi.encodeWithSignature("setPayout(address,address)", channelId, attacker));
        assertFalse(ok);
        assertEq(_payoutOf(channelId), payout);
    }

    /// @dev Every state-changing path leaves payout as it was opened.
    function test_payoutSurvivesSettleAndClose() public {
        _settle(_voucher(1, 1 ether));
        assertEq(_payoutOf(channelId), payout);
        Voucher memory v = _voucher(2, 2 ether);
        (bytes memory d, bytes memory g, bytes memory m) = _sigs(v);
        vm.prank(gateway);
        pc.close(v, d, g, m);
        assertEq(_payoutOf(channelId), payout);
    }

    // ------------------------------------------------------- 6. stolen Pi

    /// @dev The attacker holds BOTH the device and the merchant signing keys (v2's
    ///      co-located Pi) and wants the deposit. It signs a voucher for all of it,
    ///      the gateway countersigns as it would for any valid voucher, and the
    ///      transaction succeeds — but every wei lands in the merchant's payout
    ///      (cold) wallet. Neither stolen key's address, nor the attacker's own,
    ///      receives anything. In v2 the same attack paid `merchant`, a key the
    ///      attacker held.
    function test_stolenPiCannotRedirectFunds() public {
        // The thief controls these two keys; it also has a wallet of its own.
        uint256 stolenDevicePk = devicePk;
        uint256 stolenMerchantPk = merchantPk;
        uint256 attackerBefore = attacker.balance;
        uint256 deviceBefore = device.balance;
        uint256 merchantBefore = merchant.balance;

        Voucher memory v = _voucher(1, DEPOSIT);
        bytes memory sd = _sign(stolenDevicePk, v);
        bytes memory sm = _sign(stolenMerchantPk, v);
        bytes memory sg = _sign(gatewayPk, v); // honest gateway: signatures check out

        vm.prank(gateway);
        pc.settle(v, sd, sg, sm);

        assertEq(payout.balance, DEPOSIT, "the whole deposit reached the legitimate payout");
        assertEq(attacker.balance, attackerBefore, "attacker wallet: nothing");
        assertEq(merchant.balance, merchantBefore, "stolen merchant key address: nothing");
        assertEq(device.balance, deviceBefore, "stolen device key address: nothing");
        assertEq(_payoutOf(channelId), payout, "payout unchanged");
    }

    /// @dev The thief's remaining move: use the stolen merchant key to consent to a
    ///      NEW channel paying its own wallet. That needs a deposit, and the only
    ///      deposit it can bring is its own, so it can only pay itself back.
    function test_stolenMerchantKeyOnlyOpensChannelsTheThiefFunds() public {
        vm.deal(attacker, 1 ether);
        bytes memory consent = _consent(pc, device, gateway, merchant, attacker, merchantPk);
        vm.prank(attacker);
        address ch = pc.open{value: 1 ether}(device, gateway, merchant, attacker, _consentDeadline(), consent);

        (,,, address f,,,,,) = pc.channels(ch);
        assertEq(f, attacker, "the thief is the funder of its own channel");
        assertEq(address(pc).balance, DEPOSIT + 1 ether, "the victim channel's escrow is untouched");
    }
}
