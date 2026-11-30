import pytest

from shared.envcheck import env_address

KEYLIKE = "0x" + "ab" * 32  # shape of a private key; must never appear in an error


def _message(env, name):
    with pytest.raises(SystemExit) as exc:
        env_address(env, name)
    return str(exc.value)


def test_valid_address_is_checksummed():
    from eth_utils import to_checksum_address

    assert env_address({"A": "0x" + "c0" * 20}, "A") == to_checksum_address("0x" + "c0" * 20)


def test_private_key_is_rejected_without_echo():
    msg = _message({"PAYOUT_ADDRESS": KEYLIKE}, "PAYOUT_ADDRESS")
    assert "private key" in msg
    assert "ab" * 8 not in msg.lower()


@pytest.mark.parametrize("value", ["0x1234", "0x" + "zz" * 20, "hello", "0x" + "ab" * 21])
def test_malformed_values_are_rejected_without_echo(value):
    msg = _message({"X": value}, "X")
    assert value not in msg


def test_missing_is_rejected():
    assert "not set" in _message({}, "X")
