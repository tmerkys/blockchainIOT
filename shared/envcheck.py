"""Read addresses from `.env` files without ever echoing a secret.

`web3.to_checksum_address(value)` puts `value` in its error message. If someone
pastes a private key where an address belongs (both are 0x-hex), that error
prints the key to the terminal - which happened once in v3 (docs/ai_errors.md).
Every address that comes from an env file goes through `env_address` instead:
it validates first and its errors describe the value's shape, never its content.
"""

from __future__ import annotations

import re

from eth_utils import to_checksum_address

_HEX = re.compile(r"^(0x)?[0-9a-fA-F]*$")


def env_address(env: dict[str, str], name: str) -> str:
    """The checksummed address in `env[name]`, or SystemExit with a value-free message."""
    raw = (env.get(name) or "").strip()
    if not raw:
        raise SystemExit(f"{name} is not set")
    digits = raw[2:] if raw.lower().startswith("0x") else raw
    if not _HEX.match(raw):
        raise SystemExit(f"{name} is not hex ({len(raw)} characters); expected 0x + 40 hex digits")
    if len(digits) == 64:
        raise SystemExit(
            f"{name} holds 64 hex digits: that is a private key or a hash, not an address. "
            "Put the wallet's ADDRESS (0x + 40 hex digits) here, and treat that key as exposed."
        )
    if len(digits) != 40:
        raise SystemExit(f"{name} has {len(digits)} hex digits; an address has 40")
    return to_checksum_address("0x" + digits)
