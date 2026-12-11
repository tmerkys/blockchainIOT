"""Generate a merchant key INTO a merchant env file, printing only the address (v3.1 G4 prep).

    sudo -u merchant /opt/iotpay-merchant/venv/bin/python -m merchant.keygen /etc/iotpay-merchant/toll.env
    sudo -u merchant /opt/iotpay-merchant/venv/bin/python -m merchant.keygen --address /etc/iotpay-merchant/toll.env

Run as the `merchant` user, so the key is created by and readable only to that user. The
env file must already exist, be owned by the running user and have mode 600; the script
refuses to overwrite a key that is already there. The key is never printed or logged
(docs/ai_errors.md #0, #6): the only output is the new address.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

KEY_LINE = re.compile(r"^MERCHANT_PRIVATE_KEY=\S+", re.MULTILINE)


def add_key(path: Path) -> str:
    from eth_account import Account

    if not path.is_file():
        raise SystemExit(f"{path}: no such env file (create it first, mode 600)")
    st = path.stat()
    if os.name == "posix":
        if st.st_uid != os.getuid():
            raise SystemExit(f"{path}: not owned by the running user (run as the merchant user)")
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise SystemExit(f"{path}: mode must be 600")
    text = path.read_text(encoding="utf-8")
    if KEY_LINE.search(text):
        raise SystemExit(f"{path}: already has a MERCHANT_PRIVATE_KEY; refusing to replace it")
    acct = Account.create()
    text = re.sub(r"^MERCHANT_PRIVATE_KEY=\s*$\n?", "", text, flags=re.MULTILINE)
    if text and not text.endswith("\n"):
        text += "\n"
    path.write_text(text + f"MERCHANT_PRIVATE_KEY=0x{bytes(acct.key).hex()}\n", encoding="utf-8")
    return acct.address


def address_of(path: Path) -> str:
    """The address of the key already in `path` (for checks; the key is not printed)."""
    from eth_account import Account

    m = re.search(r"^MERCHANT_PRIVATE_KEY=(\S+)$", path.read_text(encoding="utf-8"), re.MULTILINE)
    if not m:
        raise SystemExit(f"{path}: no MERCHANT_PRIVATE_KEY")
    return Account.from_key(m.group(1)).address


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--address":
        print(address_of(Path(args[1])))
        return 0
    if len(args) != 1:
        raise SystemExit("usage: python -m merchant.keygen [--address] <env file>")
    print(add_key(Path(args[0])))  # the address only
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
