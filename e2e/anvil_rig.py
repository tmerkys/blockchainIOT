"""Local end-to-end rig for one service profile (v3.1, G1-G3): anvil + the v3 contract +
the real gateway app + the real merchant app + the real device agent and meter.

Everything runs in real time on this machine: anvil (automine) is the chain, the gateway
submits real `settle()` / `close()` transactions, the merchant service countersigns from
its own meter on its own clock, and the device meter reads the shared rate model on the
wall clock. Only the HTTP hops are in-process (FastAPI TestClient); TLS is tested
separately (shared/test_tls.py).

Keys are fresh random accounts funded with `anvil_setBalance`, never anvil's well-known
dev keys. Requires `anvil` on PATH and a `forge build` artifact; otherwise the tests skip.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "device"), str(ROOT / "shared")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from eth_account import Account  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from web3 import Web3  # noqa: E402
from web3.logs import DISCARD  # noqa: E402

from agent import AgentConfig, DeviceAgent, LoggingTransport, meter_for  # noqa: E402
from gateway.api import create_app as gateway_app  # noqa: E402
from gateway.merchant_client import MerchantClient  # noqa: E402
from gateway.relayer import Relayer, RelayerConfig  # noqa: E402
from merchant.service import Merchant, MerchantConfig, create_app as merchant_app  # noqa: E402
from shared.profiles import get_profile  # noqa: E402
from shared.voucher import sign_open_terms  # noqa: E402
from transport.http_client import HttpTransport  # noqa: E402

ARTIFACT = ROOT / "contracts" / "out" / "PaymentChannel.sol" / "PaymentChannel.json"
CHAIN_ID = 31337
DEPOSIT_WEI = 10**16


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _send(w3: Web3, account: Any, call: Any, value: int = 0) -> Any:
    tx = call.build_transaction({"from": account.address, "value": value, "chainId": CHAIN_ID,
                                 "nonce": w3.eth.get_transaction_count(account.address)})
    rcpt = w3.eth.wait_for_transaction_receipt(
        w3.eth.send_raw_transaction(account.sign_transaction(tx).raw_transaction), timeout=30)
    assert rcpt["status"] == 1
    return rcpt


@dataclass
class Rig:
    w3: Web3
    contract: Any
    channel: str
    payout: str
    funder: Any
    device: Any
    gateway: Any
    merchant: Merchant
    agent: DeviceAgent
    meter: Any
    g: TestClient  # the gateway app
    profile: Any
    relayer: Any = None
    buyer: Any = None  # seller-first profiles (sensor_data): device/buyer.SensorBuyer
    transport: Any = None  # HttpTransport over the in-process gateway

    def body(self, *, hold: bool = False, close: bool = False) -> dict[str, Any]:
        signed = self.agent.handle_event(self.meter.tick())
        return HttpTransport("http://x").build_request(signed, hold=hold, close=close)

    def paid(self) -> int:
        return int(self.contract.functions.channels(self.channel).call()[5])

    def channel_tuple(self) -> tuple:
        return tuple(self.contract.functions.channels(self.channel).call())


def anvil_rig(profile_id: str, *, merchant_seed: int = 7, device_seed: int = 3, deposit_wei: int = DEPOSIT_WEI):
    """Generator for a pytest fixture: yields a Rig, then stops anvil."""
    if shutil.which("anvil") is None or not ARTIFACT.exists():
        pytest.skip("needs anvil on PATH and contracts/out (forge build)")
    port = _free_port()
    proc = subprocess.Popen(["anvil", "--port", str(port), "--chain-id", str(CHAIN_ID), "--silent"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}"
        w3 = Web3(Web3.HTTPProvider(url))
        for _ in range(100):
            try:
                if w3.is_connected():
                    break
            except Exception:
                pass
            time.sleep(0.1)
        funder, device, gateway, mkey = (Account.create() for _ in range(4))
        payout = Account.create().address
        for a in (funder, gateway):
            w3.provider.make_request("anvil_setBalance", [a.address, hex(10**20)])

        art = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        abi, bytecode = art["abi"], art["bytecode"]["object"]
        addr = _send(w3, funder, w3.eth.contract(abi=abi, bytecode=bytecode).constructor())["contractAddress"]
        contract = w3.eth.contract(address=addr, abi=abi)

        merchant = Merchant(MerchantConfig(
            private_key=mkey.key.hex(), payout=payout, chain_id=CHAIN_ID, verifying_contract=addr,
            profile_id=profile_id, allowed=["testclient"], location="local_test", gain_seed=merchant_seed,
        ))
        deadline = int(w3.eth.get_block("latest")["timestamp"]) + 3600
        consent = sign_open_terms(mkey, device=device.address, gateway=gateway.address, payout=payout,
                                  deadline=deadline, chain_id=CHAIN_ID, verifying_contract=addr)
        rcpt = _send(w3, funder, contract.functions.open(device.address, gateway.address, merchant.address, payout,
                                                          deadline, bytes(consent)), value=deposit_wei)
        channel = contract.events.ChannelOpened().process_receipt(rcpt, errors=DISCARD)[0]["args"]["channel"]

        relayer = Relayer(config=RelayerConfig(
            rpc_url=url, chain_id=CHAIN_ID, payment_channel=addr, gateway_private_key=gateway.key.hex(),
            device_address=device.address, merchant_address=merchant.address, policy=True, submit=True,
            merchant_url="http://merchant", merchant_plain_http=True, service_profile=profile_id,
        ))
        relayer.merchant = MerchantClient("http://testserver", session=TestClient(merchant_app(merchant)))
        g = TestClient(gateway_app(relayer))

        profile = get_profile(profile_id)
        config = AgentConfig(channel=channel, verifying_contract=addr, chain_id=CHAIN_ID, profile=profile)
        agent = DeviceAgent(account=device, config=config, transport=LoggingTransport(stream=None))
        meter = buyer = None
        if profile.first_signer == "buyer":
            meter = meter_for(config, power_kw=None, tick_seconds=None, seed=device_seed)
        else:
            from buyer import SensorBuyer  # pinned sensor address = the merchant this rig started

            buyer = SensorBuyer(account=device, config=config, sensor_address=merchant.address)
        yield Rig(w3=w3, contract=contract, channel=channel, payout=payout, funder=funder, device=device,
                  gateway=gateway, merchant=merchant, agent=agent, meter=meter, g=g, profile=profile,
                  relayer=relayer, buyer=buyer, transport=HttpTransport("http://testserver", session=g))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
