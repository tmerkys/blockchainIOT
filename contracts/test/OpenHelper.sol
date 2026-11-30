// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";
import {PaymentChannel} from "../src/PaymentChannel.sol";

/// @notice Merchant consent for `open()` (v3, F1): an EIP-712 signature over
///         OpenTerms(device, gateway, merchant, payout, deadline) under the contract's domain.
///
/// @dev    Same ordering trap as vouchers: `_consent` calls `c.eip712Domain()`,
///         which would swallow a `vm.prank` or `vm.expectRevert` armed before it.
///         Build the consent first, then prank/expect, then call `open()`.
abstract contract OpenHelper is Test {
    bytes32 internal constant OPEN_TERMS_TYPEHASH =
        keccak256("OpenTerms(address device,address gateway,address merchant,address payout,uint64 deadline)");
    bytes32 private constant _DOMAIN_TYPEHASH =
        keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");

    uint64 internal constant CONSENT_TTL = 1 hours;

    /// @dev The default consent deadline. Constant within a test unless it warps.
    function _consentDeadline() internal view returns (uint64) {
        return uint64(block.timestamp + CONSENT_TTL);
    }

    function _openTermsDigest(PaymentChannel c, address d, address g, address m, address p, uint64 deadline)
        internal
        view
        returns (bytes32)
    {
        (, string memory name, string memory version, uint256 chainId, address verifying,,) = c.eip712Domain();
        bytes32 domain = keccak256(
            abi.encode(_DOMAIN_TYPEHASH, keccak256(bytes(name)), keccak256(bytes(version)), chainId, verifying)
        );
        return MessageHashUtils.toTypedDataHash(
            domain, keccak256(abi.encode(OPEN_TERMS_TYPEHASH, d, g, m, p, deadline))
        );
    }

    function _consent(
        PaymentChannel c,
        address d,
        address g,
        address m,
        address p,
        uint64 deadline,
        uint256 signerPk
    ) internal view returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(signerPk, _openTermsDigest(c, d, g, m, p, deadline));
        return abi.encodePacked(r, s, v);
    }

    /// @dev Consent with the default deadline (`_consentDeadline()`).
    function _consent(PaymentChannel c, address d, address g, address m, address p, uint256 signerPk)
        internal
        view
        returns (bytes memory)
    {
        return _consent(c, d, g, m, p, _consentDeadline(), signerPk);
    }

    /// @dev Open as `funder` with valid consent from `merchantPk`.
    function _openAs(
        PaymentChannel c,
        address funder_,
        uint256 value,
        address d,
        address g,
        address m,
        address p,
        uint256 merchantPk_
    ) internal returns (address) {
        uint64 deadline = _consentDeadline();
        bytes memory consent = _consent(c, d, g, m, p, deadline, merchantPk_);
        vm.prank(funder_);
        return c.open{value: value}(d, g, m, p, deadline, consent);
    }
}
