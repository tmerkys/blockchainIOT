"""merchant/keygen.py writes a key into the env file and prints only the address."""

import os
import re
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from merchant.keygen import add_key, main  # noqa: E402


def _env(tmp_path, body="MERCHANT_SERVICE_PROFILE=toll_scaled\nMERCHANT_PRIVATE_KEY=\n"):
    p = tmp_path / "toll.env"
    p.write_text(body, encoding="utf-8")
    if os.name == "posix":
        p.chmod(0o600)
    return p


def test_key_is_written_and_only_the_address_is_printed(tmp_path, capsys):
    p = _env(tmp_path)
    main([str(p)])
    out = capsys.readouterr().out.strip()
    text = p.read_text(encoding="utf-8")
    key = re.search(r"^MERCHANT_PRIVATE_KEY=(0x[0-9a-f]{64})$", text, re.MULTILINE).group(1)
    from eth_account import Account
    assert out == Account.from_key(key).address  # printed: the address, nothing else
    assert key[2:] not in out and key not in out
    assert text.count("MERCHANT_PRIVATE_KEY=") == 1 and "MERCHANT_SERVICE_PROFILE=toll_scaled" in text


def test_an_existing_key_is_never_replaced(tmp_path):
    p = _env(tmp_path, "MERCHANT_PRIVATE_KEY=0x" + "11" * 32 + "\n")
    before = p.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="refusing to replace"):
        add_key(p)
    assert p.read_text(encoding="utf-8") == before


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_readable_env_file_is_refused(tmp_path):
    p = _env(tmp_path)
    p.chmod(0o644)
    with pytest.raises(SystemExit, match="mode must be 600"):
        add_key(p)


def test_address_mode_prints_the_address_of_the_stored_key(tmp_path, capsys):
    p = _env(tmp_path)
    created = add_key(p)
    main(["--address", str(p)])
    assert capsys.readouterr().out.strip() == created
