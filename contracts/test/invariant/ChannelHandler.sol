// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {CommonBase} from "forge-std/Base.sol";
import {StdCheats} from "forge-std/StdCheats.sol";
import {StdUtils} from "forge-std/StdUtils.sol";
import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";
import {PaymentChannel} from "../../src/PaymentChannel.sol";
import {Voucher} from "../../src/VoucherLib.sol";

/// @notice Stateful-fuzz handler for PaymentChannel. The invariant campaign calls only
///         the six actions below (openChannel, openAttack, settle, close, replay, warp).
///
///         Every contract call goes through try/catch, so the handler itself never
///         reverts: with `fail_on_revert = true` a revert means a handler bug, not a
///         contract property.
///
///         Ground truth. For every settle/close/replay the handler decides, from its OWN
///         model of the channel (ghost state, not the contract's), whether the call is
///         *authorised*: target channel known and not closed, deadline not passed, all
///         three signatures by the target channel's device/gateway/merchant under this
///         deployment's EIP-712 domain, amount in (paid, deposit], nonce > last nonce.
///         The contract accepting a call the model does not authorise is counted in
///         `ghost_unauthorizedSuccess`; the contract rejecting an authorised call is
///         counted in `ghost_honestRejected` (checked in afterInvariant, so that the
///         campaign cannot pass merely because nothing ever succeeds).
///
///         Mix: HONEST_PCT % of settle/close calls are honest (all three signatures
///         valid, voucher correct, live channel); the rest are attacks with at least one
///         deviation (signature, voucher field, domain, or a closed target channel).
contract ChannelHandler is CommonBase, StdCheats, StdUtils {
    // ------------------------------------------------------------------ constants

    uint256 internal constant N_DEV = 3;
    uint256 internal constant N_GW = 2;
    uint256 internal constant N_MER = 3;
    uint256 internal constant N_FUN = 3;
    uint256 public constant MAX_CHANNELS = 32;
    uint256 public constant HONEST_PCT = 40;
    uint256 internal constant REPLAY_BUF = 16;

    // signature modes (per signer)
    uint8 internal constant SIG_VALID = 0;
    uint8 internal constant SIG_FOREIGN = 1; // another actor of the same role
    uint8 internal constant SIG_ATTACKER = 2;
    uint8 internal constant SIG_CORRUPT = 3; // empty / flipped byte / high-s malleated

    // voucher modes
    uint8 internal constant V_CORRECT = 0;
    uint8 internal constant V_STALE_NONCE = 1;
    uint8 internal constant V_LOW_AMOUNT = 2;
    uint8 internal constant V_OVER_DEPOSIT = 3;
    uint8 internal constant V_OTHER_CHANNEL = 4;
    uint8 internal constant V_EXPIRED = 5;
    uint8 internal constant V_WRONG_CHAIN = 6;
    uint8 internal constant V_WRONG_CONTRACT = 7;

    // open-attack modes
    uint8 internal constant OA_WRONG_SIGNER = 0;
    uint8 internal constant OA_PAYOUT_MISMATCH = 1;
    uint8 internal constant OA_EXPIRED = 2;
    uint8 internal constant OA_ZERO_PAYOUT = 3;

    // replay modes
    uint8 internal constant RP_SAME_SETTLE = 0;
    uint8 internal constant RP_SAME_CLOSE = 1;
    uint8 internal constant RP_OTHER_SETTLE = 2;
    uint8 internal constant RP_OTHER_CLOSE = 3;

    // action kinds (stats)
    uint8 internal constant K_HONEST = 0;
    uint8 internal constant K_ATTACK = 1;
    uint8 internal constant K_REPLAY = 2;

    bytes32 internal constant DOMAIN_TYPEHASH =
        keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");
    bytes32 internal constant VOUCHER_TYPEHASH = keccak256(
        "Voucher(address channel,uint256 nonce,uint256 cumulativeAmount,bytes32 serviceRef,uint64 deadline)"
    );
    bytes32 internal constant OPEN_TERMS_TYPEHASH =
        keccak256("OpenTerms(address device,address gateway,address merchant,address payout,uint64 deadline)");
    uint256 internal constant SECP256K1_N =
        0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141;

    // ------------------------------------------------------------------- actors

    PaymentChannel public immutable pc;
    address public immutable otherDeployment;

    address[N_DEV] internal dev;
    uint256[N_DEV] internal devPk;
    address[N_GW] internal gw;
    uint256[N_GW] internal gwPk;
    address[N_MER] internal mer;
    uint256[N_MER] internal merPk;
    address[N_FUN] internal fun;
    address public attacker;
    uint256 internal attackerPk;

    bytes32 internal sep; // this deployment's domain separator
    bytes32 internal sepWrongChain; // same contract, chainId + 1
    bytes32 internal sepWrongContract; // same chain, another deployment's address

    /// @dev Every address whose balance is compared before/after each call.
    address[] internal tracked;

    // -------------------------------------------------------------- ghost state

    struct G {
        address id;
        uint8 d;
        uint8 g;
        uint8 m;
        uint8 f;
        address payout;
        uint256 deposit;
        uint256 paidOut; // model: sum of deltas the payout should have received
        uint256 refunded; // model: refund the funder should have received at close
        uint256 lastPaid; // last observed ch.paid
        uint256 lastNonce; // last observed ch.nonce
        bool closed; // model: an accepted close happened
        bool snapTaken;
        bytes32 closedHash; // keccak of the channels() tuple right after close
        uint256 payoutBalAtClose;
    }

    G[] internal chans;
    mapping(address => uint256) internal idxPlus1;
    uint256 internal payoutCounter;

    struct Stored {
        Voucher v;
        bytes sd;
        bytes sg;
        bytes sm;
    }

    Stored[REPLAY_BUF] internal replayBuf;
    uint256 internal replayCount;

    uint256 public ghost_unauthorizedSuccess;
    uint256 public ghost_honestRejected;
    uint256 public ghost_wrongRecipient;
    uint256 public ghost_amountMismatch;
    uint256 public ghost_monotonicViolation;
    uint256 public ghost_closedMutated;
    string public ghost_lastViolation;

    // ------------------------------------------------------------------- stats

    uint256 public bootstrapOpens;
    uint256[6] public actionCalls; // openChannel, openAttack, settle, close, replay, warp
    uint256 public openOk;
    uint256 public openSkipped; // channel cap reached
    uint256[2] public honestAttempts; // [settle, close]
    uint256[2] public honestOk;
    uint256[2] public honestSkipped; // no live channel
    uint256[2] public attackAttempts;
    uint256[2] public attackRejected;
    uint256[4][3] public sigModeAttempts; // [role][mode], attack calls only
    uint256[4][3] public sigModeRejected;
    uint256[8] public voucherModeAttempts; // attack calls only
    uint256[8] public voucherModeRejected;
    uint256 public closedTargetAttempts;
    uint256 public closedTargetRejected;
    uint256[4] public openAttackAttempts;
    uint256[4] public openAttackRejected;
    uint256[4] public replayAttempts;
    uint256[4] public replayRejected;
    uint256 public replaySkipped;
    uint256 public constant SINGLE_DIMS = 11;
    uint256[11] public singleDevAttempts; // see _singleDeviation
    uint256[11] public singleDevRejected;

    // ------------------------------------------------------------- construction

    constructor(PaymentChannel pc_, PaymentChannel other_) {
        pc = pc_;
        otherDeployment = address(other_);

        for (uint256 i; i < N_DEV; ++i) {
            (dev[i], devPk[i]) = makeAddrAndKey(string.concat("inv.device.", vm.toString(i)));
            tracked.push(dev[i]);
        }
        for (uint256 i; i < N_GW; ++i) {
            (gw[i], gwPk[i]) = makeAddrAndKey(string.concat("inv.gateway.", vm.toString(i)));
            tracked.push(gw[i]);
        }
        for (uint256 i; i < N_MER; ++i) {
            (mer[i], merPk[i]) = makeAddrAndKey(string.concat("inv.merchant.", vm.toString(i)));
            tracked.push(mer[i]);
        }
        for (uint256 i; i < N_FUN; ++i) {
            fun[i] = makeAddr(string.concat("inv.funder.", vm.toString(i)));
            tracked.push(fun[i]);
        }
        (attacker, attackerPk) = makeAddrAndKey("inv.attacker");
        tracked.push(attacker);
        tracked.push(address(this));
        tracked.push(otherDeployment);
        tracked.push(address(0));

        (, string memory name, string memory version, uint256 chainId, address verifying,,) = pc_.eip712Domain();
        sep = _sep(name, version, chainId, verifying);
        sepWrongChain = _sep(name, version, chainId + 1, verifying);
        sepWrongContract = _sep(name, version, chainId, address(other_));
    }

    /// @dev Called from the test's setUp (not a fuzz target): two channels so that
    ///      settle/close/replay have a target from the first call.
    function bootstrap() external {
        _openValid(0, 10 ether);
        _openValid(1 + 3 + 6 + 18, 1 ether);
        bootstrapOpens = 2;
    }

    // ================================================================= ACTIONS

    function openChannel(uint256 seed, uint256 deposit) external {
        actionCalls[0]++;
        if (chans.length >= MAX_CHANNELS) {
            openSkipped++;
            return;
        }
        deposit = bound(deposit, 1, 100 ether);
        if (_openValid(seed, deposit)) openOk++;
    }

    function openAttack(uint256 seed, uint256 mode, uint256 deposit) external {
        actionCalls[1]++;
        seed = _mix(seed);
        uint8 md = uint8(_mix(mode) % 4);
        deposit = bound(deposit, 1, 10 ether);
        (uint8 d, uint8 g, uint8 m, uint8 f) = _pick(seed);
        address p = _freshAddress();
        address payoutArg = p;
        uint64 dl = uint64(block.timestamp + 1 hours);
        uint256 signerPk = merPk[m];

        if (md == OA_WRONG_SIGNER) {
            // consent signed by another merchant or by the attacker
            signerPk = (seed >> 128) % 2 == 0 ? merPk[(m + 1) % N_MER] : attackerPk;
        } else if (md == OA_PAYOUT_MISMATCH) {
            // merchant consented to p; funder substitutes its own address
            payoutArg = fun[f];
        } else if (md == OA_EXPIRED) {
            dl = uint64(block.timestamp - bound(seed >> 64, 1, 7 days));
        } else {
            p = address(0);
            payoutArg = address(0);
        }

        bytes memory consent = _signPacked(signerPk, _openDigest(dev[d], gw[g], mer[m], p, dl));
        address funder = fun[f];
        vm.deal(funder, funder.balance + deposit);
        uint256[] memory before = _snapBalances();

        openAttackAttempts[md]++;
        vm.prank(funder);
        try pc.open{value: deposit}(dev[d], gw[g], mer[m], payoutArg, dl, consent) {
            ghost_unauthorizedSuccess++;
            ghost_lastViolation = string.concat("openAttack accepted, mode ", vm.toString(md));
        } catch {
            openAttackRejected[md]++;
            vm.deal(funder, funder.balance - deposit);
        }
        _checkNoUnexpectedIncrease(before, address(0), 0, address(0), 0);
        _postChecks();
    }

    function settle(uint256 seed, uint256 amount, uint256 nonceStep, uint256 sigModes, uint256 voucherMode)
        external
    {
        actionCalls[2]++;
        _voucherAction(false, seed, amount, nonceStep, sigModes, voucherMode);
    }

    function close(uint256 seed, uint256 amount, uint256 nonceStep, uint256 sigModes, uint256 voucherMode)
        external
    {
        actionCalls[3]++;
        _voucherAction(true, seed, amount, nonceStep, sigModes, voucherMode);
    }

    function replay(uint256 seed, uint256 mode) external {
        actionCalls[4]++;
        if (replayCount == 0) {
            replaySkipped++;
            return;
        }
        seed = _mix(seed);
        uint8 md = uint8(_mix(mode) % 4);
        Stored memory s = replayBuf[(seed % _min(replayCount, REPLAY_BUF))];

        Call memory c;
        c.isClose = (md == RP_SAME_CLOSE || md == RP_OTHER_CLOSE);
        c.kind = K_REPLAY;
        c.v = s.v;
        c.sd = s.sd;
        c.sg = s.sg;
        c.sm = s.sm;
        if (md == RP_OTHER_SETTLE || md == RP_OTHER_CLOSE) {
            // same signatures, channel field pointed at another channel
            c.v.channel = _otherChannel(idxPlus1[s.v.channel] - 1, seed >> 8);
            // signatures were made over a different struct: none is valid for the new one
        } else {
            // unchanged voucher: signatures are by that channel's signers, right domain
            c.sigOk = [true, true, true];
        }
        c.caller = _caller(c.v.channel, seed >> 16);

        replayAttempts[md]++;
        if (!_execute(c)) replayRejected[md]++;
    }

    function warp(uint256 dt) external {
        actionCalls[5]++;
        dt = bound(dt, 0, 2 days);
        vm.warp(block.timestamp + dt);
        vm.roll(block.number + 1);
    }

    // ========================================================= voucher actions

    struct Call {
        bool isClose;
        uint8 kind;
        Voucher v;
        bytes sd;
        bytes sg;
        bytes sm;
        bool[3] sigOk;
        address caller;
    }

    struct Plan {
        uint256 src; // channel whose keys sign
        uint8 vmode;
        uint8[3] smode;
        uint256 amount;
        uint256 nonceStep;
        uint256 seed;
    }

    function _voucherAction(
        bool isClose,
        uint256 seed,
        uint256 amount,
        uint256 nonceStep,
        uint256 sigModes,
        uint256 voucherMode
    ) internal {
        uint256 a = isClose ? 1 : 0;
        uint256 n = chans.length;
        // Mode selectors are hashed: the fuzzer's edge-value bias (0, 1, max) would
        // otherwise skew the honest/attack split and the attack-mode distribution.
        // Amount and nonce step stay raw so the fuzzer can still steer boundaries.
        seed = _mix(seed);
        sigModes = _mix(sigModes);
        voucherMode = _mix(voucherMode);
        if (n == 0) return; // unreachable after bootstrap

        Plan memory p;
        p.amount = amount;
        p.nonceStep = nonceStep;
        p.seed = seed;

        if (seed % 100 < HONEST_PCT) {
            honestAttempts[a]++;
            uint256 start = (seed / 100) % n;
            bool found;
            for (uint256 k; k < n; ++k) {
                uint256 i = (start + k) % n;
                if (!chans[i].closed && chans[i].lastPaid < chans[i].deposit) {
                    p.src = i;
                    found = true;
                    break;
                }
            }
            if (!found) {
                honestSkipped[a]++;
                return;
            }
            p.vmode = V_CORRECT; // smode all SIG_VALID (zero)
            Call memory hc = _build(p, isClose, K_HONEST);
            if (_execute(hc)) honestOk[a]++;
            return;
        }

        // attack: half single-deviation (exactly one thing wrong, so every check is
        // exercised on its own), half random combinations of deviations
        Call memory c;
        if ((sigModes >> 100) % 2 == 0) {
            uint256 dim = (voucherMode >> 100) % SINGLE_DIMS;
            c = _singleDeviation(p, isClose, dim, sigModes);
            if (_authorised(c)) {
                // only possible for OTHER_CHANNEL when both channels share all three
                // signers: that voucher is legitimately valid there, so use a stale nonce
                p.vmode = V_STALE_NONCE;
                c = _build(p, isClose, K_ATTACK);
            }
            singleDevAttempts[dim]++;
        } else {
            p.src = (seed / 100) % n;
            p.smode = [uint8(sigModes % 4), uint8((sigModes / 4) % 4), uint8((sigModes / 16) % 4)];
            p.vmode = uint8(voucherMode % 8);
            c = _build(p, isClose, K_ATTACK);
            if (_authorised(c)) {
                // no deviation drawn: force a voucher-field deviation that is invalid
                // whatever the key overlap between channels (OTHER_CHANNEL excluded)
                uint8[6] memory forced =
                    [V_STALE_NONCE, V_LOW_AMOUNT, V_OVER_DEPOSIT, V_EXPIRED, V_WRONG_CHAIN, V_WRONG_CONTRACT];
                p.vmode = forced[(voucherMode / 8) % 6];
                c = _build(p, isClose, K_ATTACK);
            }
        }

        attackAttempts[a]++;
        for (uint256 r; r < 3; ++r) sigModeAttempts[r][p.smode[r]]++;
        voucherModeAttempts[p.vmode]++;
        uint256 ti = idxPlus1[c.v.channel];
        bool closedTarget = ti != 0 && chans[ti - 1].closed;
        if (closedTarget) closedTargetAttempts++;

        bool ok = _execute(c);
        if (!ok && (sigModes >> 100) % 2 == 0) singleDevRejected[(voucherMode >> 100) % SINGLE_DIMS]++;
        if (!ok) {
            attackRejected[a]++;
            for (uint256 r; r < 3; ++r) sigModeRejected[r][p.smode[r]]++;
            voucherModeRejected[p.vmode]++;
            if (closedTarget) closedTargetRejected++;
        }
    }

    /// @dev Exactly one deviation from an honest call on a live channel.
    ///      dim 0-2: signer dim (device/gateway/merchant) is foreign, attacker or corrupt;
    ///      dim 3-9: voucher mode 1-7 with all three signatures valid;
    ///      dim 10 : a closed channel, otherwise fully valid voucher and signatures.
    ///      Falls back to the nearest possible plan if no live / closed channel exists.
    function _singleDeviation(Plan memory p, bool isClose, uint256 dim, uint256 r)
        internal
        view
        returns (Call memory c)
    {
        uint256 n = chans.length;
        uint256 start = (p.seed / 100) % n;
        p.src = start;
        if (dim == 10) {
            bool found;
            for (uint256 k; k < n; ++k) {
                uint256 i = (start + k) % n;
                if (chans[i].closed && chans[i].lastPaid < chans[i].deposit) {
                    p.src = i;
                    found = true;
                    break;
                }
            }
            p.vmode = found ? V_CORRECT : V_STALE_NONCE;
            return _build(p, isClose, K_ATTACK);
        }
        for (uint256 k; k < n; ++k) {
            uint256 i = (start + k) % n;
            if (!chans[i].closed && chans[i].lastPaid < chans[i].deposit) {
                p.src = i;
                break;
            }
        }
        if (dim < 3) {
            p.smode[dim] = uint8(1 + (r >> 110) % 3);
            p.vmode = V_CORRECT;
        } else {
            p.vmode = uint8(dim - 2);
        }
        c = _build(p, isClose, K_ATTACK);
    }

    /// @dev Build voucher + signatures from a plan. Values (amount, nonce) are always
    ///      chosen relative to the TARGET channel, so that in OTHER_CHANNEL mode the
    ///      only deviation is who signed.
    function _build(Plan memory p, bool isClose, uint8 kind) internal view returns (Call memory c) {
        c.isClose = isClose;
        c.kind = kind;
        address target = chans[p.src].id;
        if (p.vmode == V_OTHER_CHANNEL) target = _otherChannel(p.src, p.seed >> 8);
        c.v = _voucherFor(p, target);
        _signAll(p, c);
        c.caller = _caller(target, p.seed >> 56);
    }

    function _voucherFor(Plan memory p, address target) internal view returns (Voucher memory v) {
        uint256 ti = idxPlus1[target];
        uint256 tPaid = ti == 0 ? 0 : chans[ti - 1].lastPaid;
        uint256 tNonce = ti == 0 ? 0 : chans[ti - 1].lastNonce;
        uint256 tDep = ti == 0 ? 1 ether : chans[ti - 1].deposit;

        v.channel = target;
        // nonce
        if (p.vmode == V_STALE_NONCE) v.nonce = bound(p.nonceStep, 0, tNonce);
        else v.nonce = tNonce + bound(p.nonceStep, 1, 3);
        // amount
        if (p.vmode == V_LOW_AMOUNT) {
            v.cumulativeAmount = bound(p.amount, 0, tPaid);
        } else if (p.vmode == V_OVER_DEPOSIT) {
            // Half of the time an excess the contract can actually pay out of other
            // channels' escrow (the real theft); otherwise up to 100 ether. A uniformly
            // large excess almost always fails on the transfer instead of on the check.
            uint256 pool = address(pc).balance;
            uint256 own = tDep > tPaid ? tDep - tPaid : 0;
            uint256 affordable = pool > own ? pool - own : 0;
            if ((p.amount >> 200) % 2 == 0 && affordable > 0) {
                v.cumulativeAmount = tDep + bound(p.amount, 1, affordable);
            } else {
                v.cumulativeAmount = tDep + bound(p.amount, 1, 100 ether);
            }
        } else if (tPaid >= tDep) {
            v.cumulativeAmount = tDep; // fully paid: no valid amount exists
        } else {
            uint256 room = tDep - tPaid;
            // half of the time a small step, so channels see many settlements
            uint256 cap = (p.amount >> 200) % 2 == 0 ? _min(room / 16 + 1, room) : room;
            v.cumulativeAmount = tPaid + bound(p.amount, 1, cap);
        }
        // deadline (inclusive: deadline == now is valid)
        if (p.vmode == V_EXPIRED) v.deadline = uint64(block.timestamp - bound(p.seed >> 32, 1, 1 days));
        else v.deadline = uint64(block.timestamp + bound(p.seed >> 32, 0, 2 days));
        v.serviceRef = keccak256(abi.encode("inv.service", p.seed, v.nonce));
    }

    /// @dev Sign c.v with the keys the plan selects; record per signer whether the
    ///      signature is valid for the TARGET channel under this deployment's domain.
    function _signAll(Plan memory p, Call memory c) internal view {
        bytes32 domain =
            p.vmode == V_WRONG_CHAIN ? sepWrongChain : (p.vmode == V_WRONG_CONTRACT ? sepWrongContract : sep);
        bytes32 digest = MessageHashUtils.toTypedDataHash(domain, _structHash(c.v));
        address[3] memory want = _wantSigners(c.v.channel);
        uint256[3] memory keys = _keysFor(p);
        bytes[3] memory sigs;
        for (uint256 r; r < 3; ++r) {
            sigs[r] = _signPacked(keys[r], digest);
            if (p.smode[r] == SIG_CORRUPT) {
                sigs[r] = _corrupt(sigs[r], (p.seed >> (48 + 2 * r)) % 3);
                c.sigOk[r] = false;
            } else {
                c.sigOk[r] = domain == sep && want[r] != address(0) && vm.addr(keys[r]) == want[r];
            }
        }
        c.sd = sigs[0];
        c.sg = sigs[1];
        c.sm = sigs[2];
    }

    function _wantSigners(address target) internal view returns (address[3] memory want) {
        uint256 ti = idxPlus1[target];
        if (ti == 0) return want;
        G storage t = chans[ti - 1];
        want = [dev[t.d], gw[t.g], mer[t.m]];
    }

    /// @dev Per role: own key of the source channel, another actor of the same role,
    ///      or the attacker. SIG_CORRUPT starts from the own key's signature.
    function _keysFor(Plan memory p) internal view returns (uint256[3] memory keys) {
        G storage src = chans[p.src];
        uint256[3] memory own = [devPk[src.d], gwPk[src.g], merPk[src.m]];
        uint256[3] memory foreign = [
            devPk[(src.d + 1 + (p.seed >> 40) % 2) % N_DEV],
            gwPk[1 - src.g],
            merPk[(src.m + 1 + (p.seed >> 41) % 2) % N_MER]
        ];
        for (uint256 r; r < 3; ++r) {
            uint8 md = p.smode[r];
            keys[r] = md == SIG_FOREIGN ? foreign[r] : (md == SIG_ATTACKER ? attackerPk : own[r]);
        }
    }

    /// @dev The model's verdict, from ghost state only.
    function _authorised(Call memory c) internal view returns (bool) {
        uint256 ti = idxPlus1[c.v.channel];
        if (ti == 0) return false;
        G storage t = chans[ti - 1];
        return !t.closed && block.timestamp <= c.v.deadline && c.sigOk[0] && c.sigOk[1] && c.sigOk[2]
            && c.v.cumulativeAmount > t.lastPaid && c.v.cumulativeAmount <= t.deposit && c.v.nonce > t.lastNonce;
    }

    /// @dev Submit, compare with the model, update ghosts. Returns whether the
    ///      contract accepted the call.
    function _execute(Call memory c) internal returns (bool ok) {
        bool allowed = _authorised(c);
        uint256 ti = idxPlus1[c.v.channel];

        address payoutAddr;
        uint256 expDelta;
        address funderAddr;
        uint256 expRefund;
        if (ti != 0) {
            G storage t = chans[ti - 1];
            payoutAddr = t.payout;
            expDelta = c.v.cumulativeAmount > t.lastPaid ? c.v.cumulativeAmount - t.lastPaid : 0;
            if (c.isClose) {
                funderAddr = fun[t.f];
                expRefund = t.deposit > c.v.cumulativeAmount ? t.deposit - c.v.cumulativeAmount : 0;
            }
        }

        uint256[] memory before = _snapBalances();
        vm.prank(c.caller);
        if (c.isClose) {
            try pc.close(c.v, c.sd, c.sg, c.sm) {
                ok = true;
            } catch {}
        } else {
            try pc.settle(c.v, c.sd, c.sg, c.sm) {
                ok = true;
            } catch {}
        }

        if (ok && !allowed) {
            ghost_unauthorizedSuccess++;
            ghost_lastViolation = string.concat(
                c.isClose ? "close" : "settle",
                " accepted without authorisation, kind ",
                vm.toString(c.kind),
                ", sigOk ",
                c.sigOk[0] ? "1" : "0",
                c.sigOk[1] ? "1" : "0",
                c.sigOk[2] ? "1" : "0"
            );
        }
        if (!ok && allowed) {
            ghost_honestRejected++;
            ghost_lastViolation = "authorised call rejected";
        }
        if (ok && ti != 0 && chans[ti - 1].closed) ghost_closedMutated++;

        if (ok) {
            _checkNoUnexpectedIncrease(before, payoutAddr, expDelta, funderAddr, expRefund);
        } else {
            _checkNoUnexpectedIncrease(before, address(0), 0, address(0), 0);
        }

        if (ok && ti != 0) {
            G storage t = chans[ti - 1];
            t.paidOut += expDelta;
            if (c.isClose) t.refunded += expRefund;
            _storeReplay(c);
        }

        _postChecks();

        // close snapshot is taken after the post-checks of the closing call itself
        if (ok && c.isClose && ti != 0 && !chans[ti - 1].closed) {
            G storage t = chans[ti - 1];
            t.closed = true;
            t.snapTaken = true;
            t.closedHash = _channelHash(t.id);
            t.payoutBalAtClose = t.payout.balance;
        }
    }

    // ============================================================ bookkeeping

    function _openValid(uint256 seed, uint256 deposit) internal returns (bool ok) {
        (uint8 d, uint8 g, uint8 m, uint8 f) = _pick(seed);
        address p = _freshAddress();
        uint64 dl = uint64(block.timestamp + 1 hours);
        bytes memory consent = _signPacked(merPk[m], _openDigest(dev[d], gw[g], mer[m], p, dl));
        address funder = fun[f];
        vm.deal(funder, funder.balance + deposit);
        uint256[] memory before = _snapBalances();

        vm.prank(funder);
        try pc.open{value: deposit}(dev[d], gw[g], mer[m], p, dl, consent) returns (address id) {
            ok = true;
            chans.push();
            G storage c = chans[chans.length - 1];
            c.id = id;
            c.d = d;
            c.g = g;
            c.m = m;
            c.f = f;
            c.payout = p;
            c.deposit = deposit;
            if (idxPlus1[id] != 0) {
                ghost_lastViolation = "channel id collision";
                ghost_unauthorizedSuccess++;
            }
            idxPlus1[id] = chans.length;
            tracked.push(p);
            before = _appendZero(before);
        } catch {
            ghost_honestRejected++;
            ghost_lastViolation = "authorised open rejected";
            vm.deal(funder, funder.balance - deposit);
        }
        _checkNoUnexpectedIncrease(before, address(0), 0, address(0), 0);
        _postChecks();
    }

    /// @dev After every call: paid/nonce never decrease; closed channels unchanged.
    function _postChecks() internal {
        uint256 n = chans.length;
        for (uint256 i; i < n; ++i) {
            G storage c = chans[i];
            (uint256 paid, uint256 nonce, bytes32 h) = _observe(c.id);
            if (paid < c.lastPaid || nonce < c.lastNonce) {
                ghost_monotonicViolation++;
                ghost_lastViolation = "paid or nonce decreased";
            }
            c.lastPaid = paid;
            c.lastNonce = nonce;
            if (c.snapTaken && (h != c.closedHash || c.payout.balance != c.payoutBalAtClose)) {
                ghost_closedMutated++;
                ghost_lastViolation = "closed channel changed";
            }
        }
    }

    /// @dev Any tracked address whose balance went up, other than the expected
    ///      recipients, is a wrong recipient. An expected recipient receiving a
    ///      different amount is an amount mismatch.
    function _checkNoUnexpectedIncrease(
        uint256[] memory before,
        address payoutAddr,
        uint256 expDelta,
        address funderAddr,
        uint256 expRefund
    ) internal {
        uint256 len = tracked.length;
        for (uint256 i; i < len; ++i) {
            address a = tracked[i];
            uint256 b = i < before.length ? before[i] : 0;
            uint256 now_ = a.balance;
            if (a != address(0) && (a == payoutAddr || a == funderAddr)) {
                uint256 exp = (a == payoutAddr ? expDelta : 0) + (a == funderAddr ? expRefund : 0);
                if (now_ != b + exp) {
                    ghost_amountMismatch++;
                    ghost_lastViolation = "recipient received a different amount";
                }
            } else if (now_ > b) {
                ghost_wrongRecipient++;
                ghost_lastViolation = string.concat("unexpected recipient ", vm.toString(a));
            }
        }
    }

    function _snapBalances() internal view returns (uint256[] memory b) {
        uint256 len = tracked.length;
        b = new uint256[](len);
        for (uint256 i; i < len; ++i) {
            b[i] = tracked[i].balance;
        }
    }

    function _appendZero(uint256[] memory a) internal pure returns (uint256[] memory b) {
        b = new uint256[](a.length + 1);
        for (uint256 i; i < a.length; ++i) {
            b[i] = a[i];
        }
    }

    function _storeReplay(Call memory c) internal {
        Stored storage s = replayBuf[replayCount % REPLAY_BUF];
        s.v = c.v;
        s.sd = c.sd;
        s.sg = c.sg;
        s.sm = c.sm;
        replayCount++;
    }

    // ================================================================ helpers

    function _pick(uint256 seed) internal pure returns (uint8 d, uint8 g, uint8 m, uint8 f) {
        d = uint8(seed % N_DEV);
        g = uint8((seed / N_DEV) % N_GW);
        m = uint8((seed / (N_DEV * N_GW)) % N_MER);
        f = uint8((seed / (N_DEV * N_GW * N_MER)) % N_FUN);
    }

    function _freshAddress() internal returns (address) {
        return address(uint160(uint256(keccak256(abi.encode("inv.payout", payoutCounter++)))));
    }

    /// @dev Another registered channel than `i`, or an unregistered address if none.
    function _otherChannel(uint256 i, uint256 r) internal view returns (address) {
        uint256 n = chans.length;
        if (n < 2) return address(uint160(uint256(keccak256(abi.encode("inv.unknown", r)))));
        uint256 j = (i + 1 + r % (n - 1)) % n;
        return chans[j].id;
    }

    /// @dev msg.sender: the channel's gateway, the attacker, its funder, its device, or
    ///      the other gateway. Anyone may submit; the caller must not matter.
    function _caller(address channel, uint256 r) internal view returns (address) {
        uint256 ti = idxPlus1[channel];
        if (ti == 0) return attacker;
        G storage t = chans[ti - 1];
        uint256 k = r % 5;
        if (k == 0) return gw[t.g];
        if (k == 1) return attacker;
        if (k == 2) return fun[t.f];
        if (k == 3) return dev[t.d];
        return gw[1 - t.g];
    }

    function _sep(string memory name, string memory version, uint256 chainId, address verifying)
        internal
        pure
        returns (bytes32)
    {
        return keccak256(abi.encode(DOMAIN_TYPEHASH, keccak256(bytes(name)), keccak256(bytes(version)), chainId, verifying));
    }

    function _structHash(Voucher memory v) internal pure returns (bytes32) {
        return keccak256(abi.encode(VOUCHER_TYPEHASH, v.channel, v.nonce, v.cumulativeAmount, v.serviceRef, v.deadline));
    }

    function _openDigest(address d, address g, address m, address p, uint64 dl) internal view returns (bytes32) {
        return MessageHashUtils.toTypedDataHash(sep, keccak256(abi.encode(OPEN_TERMS_TYPEHASH, d, g, m, p, dl)));
    }

    function _signPacked(uint256 pk, bytes32 digest) internal pure returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    /// @dev 0: empty; 1: one byte of r flipped; 2: high-s malleated twin (valid
    ///      secp256k1 signature, rejected by OpenZeppelin's ECDSA).
    function _corrupt(bytes memory sig, uint256 kind) internal pure returns (bytes memory) {
        if (kind == 0) return "";
        if (kind == 1) {
            sig[0] = bytes1(uint8(sig[0]) ^ 0x01);
            return sig;
        }
        bytes32 r;
        bytes32 s;
        uint8 v;
        assembly {
            r := mload(add(sig, 32))
            s := mload(add(sig, 64))
            v := byte(0, mload(add(sig, 96)))
        }
        return abi.encodePacked(r, bytes32(SECP256K1_N - uint256(s)), v == 27 ? uint8(28) : uint8(27));
    }

    function _observe(address id) internal view returns (uint256 paid, uint256 nonce, bytes32 h) {
        (bool ok, bytes memory ret) = address(pc).staticcall(abi.encodeCall(pc.channels, (id)));
        if (!ok) return (0, 0, bytes32(0));
        assembly {
            paid := mload(add(ret, add(32, mul(5, 32))))
            nonce := mload(add(ret, add(32, mul(6, 32))))
        }
        h = keccak256(ret);
    }

    function _channelHash(address id) internal view returns (bytes32 h) {
        (,, h) = _observe(id);
    }

    function _mix(uint256 x) internal pure returns (uint256) {
        return uint256(keccak256(abi.encode(x, "inv.mix")));
    }

    function _min(uint256 a, uint256 b) internal pure returns (uint256) {
        return a < b ? a : b;
    }

    // ============================================================ test views

    function channelCount() external view returns (uint256) {
        return chans.length;
    }

    function ghost(uint256 i)
        external
        view
        returns (address id, address payout, uint256 deposit, uint256 paidOut, uint256 refunded, bool closed)
    {
        G storage c = chans[i];
        return (c.id, c.payout, c.deposit, c.paidOut, c.refunded, c.closed);
    }

    function closedSnapshot(uint256 i) external view returns (bool taken, bytes32 h, uint256 payoutBal) {
        G storage c = chans[i];
        return (c.snapTaken, c.closedHash, c.payoutBalAtClose);
    }

    function observedPaid(uint256 i) external view returns (uint256 paid) {
        (paid,,) = _observe(chans[i].id);
    }

    function observedHash(uint256 i) external view returns (bytes32 h) {
        (,, h) = _observe(chans[i].id);
    }

    function successfulSettles() external view returns (uint256) {
        return honestOk[0];
    }

    function successfulCloses() external view returns (uint256) {
        return honestOk[1];
    }
}
