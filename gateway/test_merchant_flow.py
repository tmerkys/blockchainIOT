"""v3 F3-I through the gateway: Pi -> gateway -> merchant service -> (chain).

Real gateway app, real merchant app (in-process), real device agent + meter. Policy
on. No chain: the relayer builds calldata (submit off), and `_submit` is spied to
prove whether a transaction would have been sent.
"""

import sys
from pathlib import Path

import pytest
from eth_account import Account
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for, refuse_merchant_key  # noqa: E402
from gateway.api import create_app as gateway_app  # noqa: E402
from gateway.merchant_client import MerchantClient  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app as merchant_app  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from transport.http_client import HttpTransport  # noqa: E402

CHAIN_ID = 84532
CONTRACT = "0x00000000000000000000000000000000000000cD"
CHANNEL = "0x00000000000000000000000000000000000000AB"
PAYOUT = "0x00000000000000000000000000000000000000Ee"
EV = get_profile("ev_charging")


@pytest.fixture
def rig():
    device, gateway, merchant_key = Account.create(), Account.create(), Account.create()
    merchant = Merchant(MerchantConfig(
        private_key=merchant_key.key.hex(), payout=PAYOUT, chain_id=CHAIN_ID, verifying_contract=CONTRACT,
        profile_id="ev_charging", allowed=["testclient"], location="pi_separate_process", gain_seed=5,
    ))
    mclient = TestClient(merchant_app(merchant))
    relayer = Relayer(config=RelayerConfig(
        chain_id=CHAIN_ID, payment_channel=CONTRACT, gateway_private_key=gateway.key.hex(),
        device_address=device.address, merchant_address=merchant.address, policy=True,
        merchant_url="http://merchant", merchant_plain_http=True,  # transport is not under test here (F4: test_tls.py)
    ))
    relayer.policy._paid_of = lambda ch: 0
    relayer.merchant = MerchantClient("http://testserver", session=mclient)
    calls = []
    real = relayer._submit
    relayer._submit = lambda tx, result: (calls.append(tx), real(tx, result))[1]
    gclient = TestClient(gateway_app(relayer))
    config = AgentConfig(channel=CHANNEL, verifying_contract=CONTRACT, chain_id=CHAIN_ID, profile=EV)
    agent = DeviceAgent(account=device, config=config, transport=LoggingTransport(stream=None))
    meter = meter_for(config, power_kw=50.0, tick_seconds=2.0, seed=9)
    meter.start_session("flow")
    yield {"g": gclient, "agent": agent, "meter": meter, "calls": calls, "merchant": merchant,
           "relayer": relayer, "merchant_key": merchant_key}


def _body(rig, *, hold=False):
    signed = rig["agent"].handle_event(rig["meter"].tick())
    return HttpTransport("http://x").build_request(signed, hold=hold)


def test_gateway_gets_the_countersignature_from_the_merchant_service(rig):
    r = rig["g"].post("/voucher", json=_body(rig))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["merchant"] == rig["merchant"].address
    assert out["merchantLocation"] == "pi_separate_process"
    assert out["merchantMs"] is not None and out["merchantMs"] >= 0
    assert len(rig["calls"]) == 1


def test_device_supplied_merchant_signature_is_refused(rig):
    """The device must not hold the merchant key; a gateway in service mode refuses
    a sigMerchant from the device rather than use it."""
    body = _body(rig)
    body["sigMerchant"] = "0x" + "11" * 65
    r = rig["g"].post("/voucher", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "merchant_sig_from_device")
    assert rig["calls"] == []


def test_merchant_meter_mismatch_reaches_the_device_and_sends_nothing(rig):
    """A device over-reporting by 30%: the gateway's rate policy still admits it (well
    under the physical maximum), the merchant's own meter does not."""
    import shared.voucher as sv
    from eth_account.messages import encode_typed_data

    good = _body(rig)
    units = int(good["service"]["cumulativeUnits"] * 1.30)
    fields = {**good["service"], "cumulativeUnits": units}
    v = {**good["voucher"], "cumulativeAmount": str(EV.amount(units)),
         "serviceRef": "0x" + EV.service_ref(fields).hex()}
    voucher = sv.Voucher(**{**v, "cumulativeAmount": int(v["cumulativeAmount"])})
    sig = rig["agent"].account.sign_message(encode_typed_data(
        full_message=voucher.to_typed_data(chain_id=CHAIN_ID, verifying_contract=CONTRACT))).signature
    body = {**good, "voucher": v, "service": fields, "sigDevice": "0x" + bytes(sig).hex()}
    r = rig["g"].post("/voucher", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "meter_mismatch"), r.text
    assert rig["calls"] == []


def test_hold_path_is_countersigned_too_and_close_reuses_it(rig):
    bodies = [_body(rig, hold=True) for _ in range(5)]
    held = [rig["g"].post("/voucher", json=b) for b in bodies]
    assert all(r.status_code == 200 and r.json()["held"] for r in held), [r.text for r in held]
    assert all(r.json()["merchantLocation"] == "pi_separate_process" for r in held)
    assert rig["calls"] == []
    # close resends the exact last held voucher: a resubmission for the policy AND the
    # merchant (stored signature, no new reading, no clock check), then one transaction.
    close = {k: v for k, v in bodies[-1].items() if k != "hold"}
    close["close"] = True
    r = rig["g"].post("/voucher", json=close)
    assert r.status_code == 200, r.text
    assert r.json()["closed"] is True and len(rig["calls"]) == 1


def test_unreachable_merchant_is_the_gateways_problem_503(rig):
    import requests

    class Dead:
        def post(self, *a, **k):
            raise requests.ConnectionError("no route")

    rig["relayer"].merchant = MerchantClient("http://10.255.255.1:8100", session=Dead())
    r = rig["g"].post("/voucher", json=_body(rig))
    assert r.status_code == 503
    assert rig["calls"] == []


def test_device_refuses_to_start_with_the_merchant_key_in_its_env(rig):
    with pytest.raises(SystemExit, match="MERCHANT_PRIVATE_KEY"):
        refuse_merchant_key({"MERCHANT_PRIVATE_KEY": rig["merchant_key"].key.hex()})
    with pytest.raises(SystemExit, match="MERCHANT_PRIVATE_KEY"):
        AgentConfig.from_env({"CHANNEL_ADDRESS": CHANNEL, "VERIFYING_CONTRACT": CONTRACT, "CHAIN_ID": "84532",
                              "MERCHANT_PRIVATE_KEY": rig["merchant_key"].key.hex()})


def test_no_device_code_reads_the_merchant_key():
    """Static check: outside the refusal guard, nothing under device/ mentions the key."""
    hits = []
    for f in (_ROOT / "device").rglob("*.py"):
        if f.name.startswith("test_"):
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "MERCHANT_PRIVATE_KEY" in line:
                hits.append(f"{f.name}:{i}")
    assert all(h.startswith("agent.py:") for h in hits), hits
    assert len(hits) <= 2  # the guard's check and its message


def test_device_section_of_env_example_has_no_merchant_key():
    text = (_ROOT / ".env.example").read_text(encoding="utf-8")
    device_section = text.split("# --- device, on the Pi", 1)[1]
    assert "MERCHANT_PRIVATE_KEY=" not in device_section


def test_a_merchant_refusal_does_not_advance_the_gateway_policy(rig):
    """Regression (found in the F3 anvil run): the policy used to record a voucher
    before the merchant answered, so a refused voucher became the channel's latest
    and the last good voucher could no longer close (stale_nonce)."""
    from eth_account.messages import encode_typed_data

    import shared.voucher as sv

    good = _body(rig, hold=True)
    assert rig["g"].post("/voucher", json=good).status_code == 200
    # the next voucher over-reports by 30%: the merchant refuses it
    nxt = _body(rig, hold=True)
    units = int(nxt["service"]["cumulativeUnits"] * 1.30)
    fields = {**nxt["service"], "cumulativeUnits": units}
    v = {**nxt["voucher"], "cumulativeAmount": str(EV.amount(units)), "serviceRef": "0x" + EV.service_ref(fields).hex()}
    voucher = sv.Voucher(**{**v, "cumulativeAmount": int(v["cumulativeAmount"])})
    sig = rig["agent"].account.sign_message(encode_typed_data(
        full_message=voucher.to_typed_data(chain_id=CHAIN_ID, verifying_contract=CONTRACT))).signature
    r = rig["g"].post("/voucher", json={**nxt, "voucher": v, "service": fields, "sigDevice": "0x" + bytes(sig).hex()})
    assert (r.status_code, r.json()["code"]) == (422, "meter_mismatch")
    # closing with the last GOOD voucher still works
    close = {k: val for k, val in good.items() if k != "hold"}
    close["close"] = True
    r = rig["g"].post("/voucher", json=close)
    assert r.status_code == 200, r.text
    assert r.json()["closed"] and len(rig["calls"]) == 1


def test_pc_load_env_returns_environment_overrides(tmp_path, monkeypatch):
    """The PC-side twin of #21: gateway_serve.py reads its flags from load_env's dict."""
    from scripts.e2e_m1 import load_env

    f = tmp_path / ".env"
    f.write_text("GATEWAY_PORT=8000\nRPC_URL=http://file\n", encoding="utf-8")
    monkeypatch.setenv("GATEWAY_PORT", "8002")
    monkeypatch.delenv("RPC_URL", raising=False)
    env = load_env(f)
    assert env["GATEWAY_PORT"] == "8002" and env["RPC_URL"] == "http://file"
    # #22: a key that exists ONLY in the environment (an overlay flag) must be there too
    monkeypatch.setenv("ONLY_IN_ENV_FLAG", "1")
    assert load_env(f)["ONLY_IN_ENV_FLAG"] == "1"
