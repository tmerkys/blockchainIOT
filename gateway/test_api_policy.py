"""v3 F2 through the HTTP API: 422 + reason code and NO transaction; the hold path."""

import sys
import time
from pathlib import Path

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from fastapi.testclient import TestClient
from hexbytes import HexBytes

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from gateway.api import create_app  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from shared.voucher import Voucher  # noqa: E402

CHAIN_ID = 84532
PAYMENT_CHANNEL = "0x00000000000000000000000000000000000000cD"
CHANNEL = "0x00000000000000000000000000000000000000AB"
EV = get_profile("ev_charging")
DEVICE, MERCHANT, GATEWAY = Account.create(), Account.create(), Account.create()


@pytest.fixture
def app_and_calls():
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=PAYMENT_CHANNEL, gateway_private_key=GATEWAY.key.hex(),
        device_address=DEVICE.address, merchant_address=MERCHANT.address, policy=True,
    ))
    relayer.policy._paid_of = lambda ch: 0  # no RPC in unit tests
    calls = []
    real_submit = relayer._submit
    relayer._submit = lambda tx, result: (calls.append(tx), real_submit(tx, result))[1]
    with TestClient(create_app(relayer)) as client:
        yield client, calls


def _sign(account, v: dict) -> str:
    msg = encode_typed_data(full_message=Voucher(**v).to_typed_data(chain_id=CHAIN_ID, verifying_contract=PAYMENT_CHANNEL))
    return HexBytes(Account.sign_message(msg, private_key=account.key).signature).to_0x_hex()


def _body(units: int, *, nonce=1, session="s1", ts=None, amount=None, hold=False, close=False, profile="ev_charging"):
    ts = int(time.time()) if ts is None else ts
    fields = {"sessionId": session, "cumulativeUnits": units, "timestamp": ts}
    v = {
        "channel": CHANNEL, "nonce": nonce,
        "cumulativeAmount": EV.amount(units) if amount is None else amount,
        "serviceRef": "0x" + EV.service_ref(fields).hex(), "deadline": ts + 300,
    }
    body = {"voucher": v, "sigDevice": _sign(DEVICE, v), "profile": profile, "service": fields}
    if hold:
        body["hold"] = True
    else:
        body["sigMerchant"] = _sign(MERCHANT, v)
    if close:
        body["close"] = True
    return body


def test_plausible_voucher_passes_and_reports_its_profile(app_and_calls):
    client, calls = app_and_calls
    r = client.post("/voucher", json=_body(20_000))
    assert r.status_code == 200, r.text
    assert r.json()["profile"] == "ev_charging"
    assert len(calls) == 1  # went on to build/submit (calldata-only here)


@pytest.mark.parametrize("case,expected", [
    ("implausible_rate", "implausible_rate"),
    ("amount_mismatch", "amount_mismatch"),
    ("serviceRef_mismatch", "serviceRef_mismatch"),
    ("profile_mismatch", "profile_mismatch"),
    ("service_missing", "service_missing"),
])
def test_rejections_are_422_with_code_and_send_no_transaction(app_and_calls, case, expected):
    client, calls = app_and_calls
    body = _body(20_000)
    if case == "implausible_rate":
        body = _body(100 * 1_000_000)  # 100 kWh in the channel's first voucher
    elif case == "amount_mismatch":
        body = _body(20_000, amount=EV.amount(20_000) + EV.amount(1_000))
    elif case == "serviceRef_mismatch":
        body["service"] = {**body["service"], "cumulativeUnits": 19_999}
    elif case == "profile_mismatch":
        body["profile"] = "ev_charging_scaled"
    elif case == "service_missing":
        del body["service"]
    r = client.post("/voucher", json=body)
    assert r.status_code == 422
    assert r.json()["code"] == expected
    assert r.json()["submitted"] is False
    assert calls == []  # no transaction was built or sent


def test_budget_code_reaches_the_api(app_and_calls, monkeypatch):
    from gateway import policy as policy_mod

    client, calls = app_and_calls
    relayer = client.app.state.relayer

    def boom(*a, **k):
        raise policy_mod.PolicyRejected(policy_mod.BUDGET_EXCEEDED, "test")

    monkeypatch.setattr(relayer.policy, "admit", boom)
    r = client.post("/voucher", json=_body(20_000))
    assert (r.status_code, r.json()["code"], calls) == (422, "budget_exceeded", [])


def test_hold_path_checks_policy_and_sends_nothing(app_and_calls):
    client, calls = app_and_calls
    ts = int(time.time())
    r1 = client.post("/voucher", json=_body(20_000, nonce=1, ts=ts, hold=True))
    assert r1.status_code == 200, r1.text
    assert (r1.json()["held"], r1.json()["submitted"], r1.json()["calldata"]) == (True, False, "")
    # The held path is still policed.
    r2 = client.post("/voucher", json=_body(50 * 1_000_000, nonce=2, ts=ts, hold=True))
    assert (r2.status_code, r2.json()["code"]) == (422, "implausible_rate")
    assert calls == []
    # The last held voucher is then submitted with close (a resubmission for the policy).
    r3 = client.post("/voucher", json=_body(20_000, nonce=1, ts=ts, close=True))
    assert r3.status_code == 200, r3.text
    assert r3.json()["closed"] is True and len(calls) == 1


def test_hold_and_close_together_are_refused(app_and_calls):
    client, _ = app_and_calls
    body = _body(20_000, hold=True)
    body["close"] = True
    assert client.post("/voucher", json=body).status_code == 422
