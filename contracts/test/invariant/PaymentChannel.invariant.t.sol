// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test, console} from "forge-std/Test.sol";
import {PaymentChannel} from "../../src/PaymentChannel.sol";
import {ChannelHandler} from "./ChannelHandler.sol";

/// @notice Invariant (stateful fuzz) campaign over PaymentChannel. Six safety
///         properties, I1–I6 (see docs/invariants.md). They are checked by invariant
///         testing over the sequences the handler can generate; this is testing, not a
///         formal proof.
///
///         Non-vacuity, three layers:
///         (a) afterInvariant: every authorised call in the run was accepted
///             (`ghost_honestRejected == 0`), so a passing run cannot come from a
///             handler that never manages to settle;
///         (b) afterInvariant appends the run's action statistics to
///             `cache/invariant/stats.jsonl`;
///         (c) `scripts/invariant_coverage_check.py` aggregates that file after the
///             campaign and fails if successful open/settle/close or any attack mode
///             fall below the floors documented there.
contract PaymentChannelInvariantTest is Test {
    string internal constant STATS_DIR = "cache/invariant";
    string internal constant STATS_FILE = "cache/invariant/stats.jsonl";

    PaymentChannel internal pc;
    PaymentChannel internal other;
    ChannelHandler internal handler;

    function setUp() public {
        vm.warp(1_750_000_000); // a realistic timestamp, so "expired" deadlines exist
        pc = new PaymentChannel();
        other = new PaymentChannel(); // only its address is used, as a foreign domain
        handler = new ChannelHandler(pc, other);
        handler.bootstrap();

        bytes4[] memory selectors = new bytes4[](6);
        selectors[0] = ChannelHandler.openChannel.selector;
        selectors[1] = ChannelHandler.openAttack.selector;
        selectors[2] = ChannelHandler.settle.selector;
        selectors[3] = ChannelHandler.close.selector;
        selectors[4] = ChannelHandler.replay.selector;
        selectors[5] = ChannelHandler.warp.selector;
        targetSelector(FuzzSelector({addr: address(handler), selectors: selectors}));
        targetContract(address(handler));

        vm.createDir(STATS_DIR, true);
    }

    // ------------------------------------------------------------------ I1

    /// @notice Conservation of funds, per channel and globally.
    function invariant_I1_conservation() public view {
        uint256 n = handler.channelCount();
        uint256 sumDepositOpen;
        uint256 sumPaidOpen;
        for (uint256 i; i < n; ++i) {
            (,, uint256 deposit, uint256 paidOut, uint256 refunded, bool closed) = handler.ghost(i);
            uint256 paid = handler.observedPaid(i);
            // (deposit - paid) is only defined for paid <= deposit; an over-paid channel is
            // paid from other channels' escrow, which the sums below alone would not reveal
            assertLe(paid, deposit, "I1: channel paid beyond its deposit");
            assertEq(paid, paidOut, "I1: ch.paid != ghostPaidOut");
            if (closed) {
                assertEq(paidOut + refunded, deposit, "I1: closed channel does not balance");
            } else {
                // paidOut + refunded + (deposit - paid) == deposit, without underflow
                assertEq(paidOut + refunded + deposit, deposit + paid, "I1: open channel does not balance");
                sumDepositOpen += deposit;
                sumPaidOpen += paid;
            }
        }
        // balance == sum over open channels of (deposit - paid)
        assertEq(address(pc).balance + sumPaidOpen, sumDepositOpen, "I1: contract balance");
    }

    // ------------------------------------------------------------------ I2

    /// @notice Funds reach only the channel's payout; the remainder only its funder.
    function invariant_I2_onlyPayoutAndFunder() public view {
        assertEq(handler.ghost_wrongRecipient(), 0, "I2: value reached an unexpected address");
        assertEq(handler.ghost_amountMismatch(), 0, "I2: payout/funder received a wrong amount");
        uint256 n = handler.channelCount();
        for (uint256 i; i < n; ++i) {
            (, address payout,, uint256 paidOut,,) = handler.ghost(i);
            assertEq(payout.balance, paidOut, "I2: payout balance != ghostPaidOut");
        }
    }

    // ------------------------------------------------------------------ I3

    /// @notice No state change without all three valid signatures and a valid voucher
    ///         (or, for open, valid merchant consent).
    function invariant_I3_noUnauthorisedSuccess() public view {
        assertEq(handler.ghost_unauthorizedSuccess(), 0, handler.ghost_lastViolation());
    }

    // ------------------------------------------------------------------ I4

    /// @notice paid and nonce never decrease.
    function invariant_I4_monotonic() public view {
        assertEq(handler.ghost_monotonicViolation(), 0, "I4: paid or nonce decreased");
    }

    // ------------------------------------------------------------------ I5

    /// @notice A closed channel never changes again.
    function invariant_I5_closedImmutable() public view {
        assertEq(handler.ghost_closedMutated(), 0, "I5: closed channel changed");
        uint256 n = handler.channelCount();
        for (uint256 i; i < n; ++i) {
            (bool taken, bytes32 h, uint256 payoutBal) = handler.closedSnapshot(i);
            if (!taken) continue;
            (, address payout,,,,) = handler.ghost(i);
            assertEq(handler.observedHash(i), h, "I5: closed channel fields changed");
            assertEq(payout.balance, payoutBal, "I5: closed channel payout balance changed");
        }
    }

    // ------------------------------------------------------------------ I6

    /// @notice Solvency: the contract can always refund every open channel.
    function invariant_I6_solvency() public view {
        uint256 n = handler.channelCount();
        uint256 sumDepositOpen;
        uint256 sumPaidOpen;
        for (uint256 i; i < n; ++i) {
            (,, uint256 deposit,,, bool closed) = handler.ghost(i);
            if (closed) continue;
            uint256 paid = handler.observedPaid(i);
            // each open channel's remainder (deposit - paid) must be non-negative on its own
            assertLe(paid, deposit, "I6: channel paid beyond its deposit");
            sumDepositOpen += deposit;
            sumPaidOpen += paid;
        }
        // balance >= sum over open channels of (deposit - paid)
        assertGe(address(pc).balance + sumPaidOpen, sumDepositOpen, "I6: contract cannot cover open channels");
    }

    // -------------------------------------------------------------- summary

    function invariant_callSummary() public view {
        console.log("channels", handler.channelCount(), "bootstrap", handler.bootstrapOpens());
        console.log("open ok / skipped(cap)", handler.openOk(), handler.openSkipped());
        console.log("honest settle ok / attempts", handler.honestOk(0), handler.honestAttempts(0));
        console.log("honest close ok / attempts", handler.honestOk(1), handler.honestAttempts(1));
        console.log("attack settle rejected / attempts", handler.attackRejected(0), handler.attackAttempts(0));
        console.log("attack close rejected / attempts", handler.attackRejected(1), handler.attackAttempts(1));
        console.log("closed-target rejected / attempts", handler.closedTargetRejected(), handler.closedTargetAttempts());
    }

    // --------------------------------------------------------- non-vacuity

    function afterInvariant() public {
        // (a) every authorised call was accepted. Only the isolated per-invariant matrix of
        //     scripts/mutation_check.py sets INVARIANT_MATRIX_NO_AFTER, so that a mutant that
        //     also breaks liveness does not stop a single-property campaign before that
        //     property has been checked; every other run keeps this assertion.
        if (!vm.envOr("INVARIANT_MATRIX_NO_AFTER", false)) {
            assertEq(handler.ghost_honestRejected(), 0, "an authorised call was rejected");
        }
        // (b) per-run statistics for the campaign-level coverage check (c)
        vm.writeLine(STATS_FILE, _statsJson());
    }

    function _statsJson() internal view returns (string memory s) {
        s = string.concat(
            '{"open_ok":',
            vm.toString(handler.openOk()),
            ',"open_skipped":',
            vm.toString(handler.openSkipped()),
            ',"settle_ok":',
            vm.toString(handler.honestOk(0)),
            ',"close_ok":',
            vm.toString(handler.honestOk(1)),
            ',"honest_attempts":[',
            vm.toString(handler.honestAttempts(0)),
            ",",
            vm.toString(handler.honestAttempts(1)),
            '],"honest_skipped":[',
            vm.toString(handler.honestSkipped(0)),
            ",",
            vm.toString(handler.honestSkipped(1)),
            "]"
        );
        s = string.concat(
            s,
            ',"attack_attempts":[',
            vm.toString(handler.attackAttempts(0)),
            ",",
            vm.toString(handler.attackAttempts(1)),
            '],"attack_rejected":[',
            vm.toString(handler.attackRejected(0)),
            ",",
            vm.toString(handler.attackRejected(1)),
            '],"closed_target":[',
            vm.toString(handler.closedTargetAttempts()),
            ",",
            vm.toString(handler.closedTargetRejected()),
            "]"
        );
        s = string.concat(s, ',"sig_attempts":', _sigMatrix(true), ',"sig_rejected":', _sigMatrix(false));
        s = string.concat(
            s,
            ',"voucher_attempts":',
            _arr8(true),
            ',"voucher_rejected":',
            _arr8(false),
            ',"open_attack_attempts":',
            _arr4(0),
            ',"open_attack_rejected":',
            _arr4(1),
            ',"replay_attempts":',
            _arr4(2),
            ',"replay_rejected":',
            _arr4(3)
        );
        s = string.concat(
            s,
            ',"single_attempts":',
            _arr11(true),
            ',"single_rejected":',
            _arr11(false),
            ',"replay_skipped":',
            vm.toString(handler.replaySkipped()),
            ',"actions":[',
            vm.toString(handler.actionCalls(0)),
            ",",
            vm.toString(handler.actionCalls(1)),
            ",",
            vm.toString(handler.actionCalls(2)),
            ",",
            vm.toString(handler.actionCalls(3)),
            ",",
            vm.toString(handler.actionCalls(4)),
            ",",
            vm.toString(handler.actionCalls(5)),
            "]}"
        );
    }

    function _sigMatrix(bool attempts) internal view returns (string memory s) {
        s = "[";
        for (uint256 r; r < 3; ++r) {
            s = string.concat(s, r == 0 ? "[" : ",[");
            for (uint256 m; m < 4; ++m) {
                uint256 x = attempts ? handler.sigModeAttempts(r, m) : handler.sigModeRejected(r, m);
                s = string.concat(s, m == 0 ? "" : ",", vm.toString(x));
            }
            s = string.concat(s, "]");
        }
        s = string.concat(s, "]");
    }

    function _arr8(bool attempts) internal view returns (string memory s) {
        s = "[";
        for (uint256 i; i < 8; ++i) {
            uint256 x = attempts ? handler.voucherModeAttempts(i) : handler.voucherModeRejected(i);
            s = string.concat(s, i == 0 ? "" : ",", vm.toString(x));
        }
        s = string.concat(s, "]");
    }

    function _arr11(bool attempts) internal view returns (string memory s) {
        s = "[";
        for (uint256 i; i < 11; ++i) {
            uint256 x = attempts ? handler.singleDevAttempts(i) : handler.singleDevRejected(i);
            s = string.concat(s, i == 0 ? "" : ",", vm.toString(x));
        }
        s = string.concat(s, "]");
    }

    function _arr4(uint256 which) internal view returns (string memory s) {
        s = "[";
        for (uint256 i; i < 4; ++i) {
            uint256 x;
            if (which == 0) x = handler.openAttackAttempts(i);
            else if (which == 1) x = handler.openAttackRejected(i);
            else if (which == 2) x = handler.replayAttempts(i);
            else x = handler.replayRejected(i);
            s = string.concat(s, i == 0 ? "" : ",", vm.toString(x));
        }
        s = string.concat(s, "]");
    }
}
