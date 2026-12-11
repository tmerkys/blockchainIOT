"""E2 gateway stack: all four variants' gateways side by side, selected by port (no switching).

    python experiments/e2_stack.py provision      # open the day's channels (live; costs gas)
    python experiments/e2_stack.py start | status | stop

Every gateway reads the one repo `.env` (keys stay in that ACL-restricted file) plus
per-variant environment overrides; no key is copied anywhere.

  variant  port  code                          device link  merchant link            receipts
  V0       8010  results-v2 worktree (v2)      plain HTTP   (device countersigns)    -
  V1       8011  v3                            plain HTTP   plain HTTP :8101         off
  V2       8012  v3                            TLS 1.3      mTLS :8100               off
  V3       8013  v3                            TLS 1.3      mTLS :8100               on

V0 runs on the deployed v2 contract (runtime bytecode verified identical to results-v2)
with a v2 channel whose merchant is a throwaway "legacy merchant" key that exists only in
the Pi's V0 config (docs/decisions.md, E2). V1-V3 run on the v3 contract.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

V2_WORKTREE = REPO_ROOT.parent / "iotpay-v2"
STATE_DIR = Path(tempfile.gettempdir()) / "iotpay-e2"

# Live values by default; a dry run points E2_CONFIG at a JSON file overriding any of them
# (anvil RPC and chain id, its contracts, a local merchant, another channels file).
CFG: dict[str, Any] = {
    "rpc_url": None,  # None = the repo .env's RPC_URL
    "chain_id": 84532,
    "v2_contract": "0xb746530c7e38aB163dE7238f70FE1e91c5E14bF9",
    "v3_contract": "0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8",
    "merchant_https": "https://192.168.32.65:8100",
    "merchant_http": "http://192.168.32.65:8101",
    "merchant_address": None,  # None = the repo .env's MERCHANT_ADDRESS
    "payout": None,  # None = the repo .env's PAYOUT_ADDRESS
    "profile": "ev_charging_scaled",
    "gateway_ip": "192.168.32.54",  # the PC, as the Pi reaches it
    "channels_file": str(REPO_ROOT / "experiments" / "results" / "e2_channels.json"),  # addresses only
}
if os.environ.get("E2_CONFIG"):
    CFG.update(json.loads(Path(os.environ["E2_CONFIG"]).read_text(encoding="utf-8")))
CHANNELS_FILE = Path(CFG["channels_file"])
V2_CONTRACT = CFG["v2_contract"]
V3_CONTRACT = CFG["v3_contract"]
PROFILE = CFG["profile"]

GATEWAYS: dict[str, dict[str, Any]] = {
    "V0": {"port": 8010, "scheme": "http", "code": "v2", "env": {}},
    "V1": {"port": 8011, "scheme": "http", "code": "v3", "env": {
        "GATEWAY_PLAIN_HTTP": "1", "GATEWAY_RECEIPTS": "0",
        "MERCHANT_URL": CFG["merchant_http"], "GATEWAY_MERCHANT_PLAIN_HTTP": "1"}},
    "V2": {"port": 8012, "scheme": "https", "code": "v3", "env": {
        "GATEWAY_RECEIPTS": "0", "MERCHANT_URL": CFG["merchant_https"]}},
    "V3": {"port": 8013, "scheme": "https", "code": "v3", "env": {
        "GATEWAY_RECEIPTS": "1", "MERCHANT_URL": CFG["merchant_https"]}},
}


def channels() -> dict[str, Any]:
    if not CHANNELS_FILE.exists():
        raise SystemExit(f"no {CHANNELS_FILE.name}: run `provision` first")
    return json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))


def gateway_env(variant: str, ch: dict[str, Any]) -> dict[str, str]:
    g = GATEWAYS[variant]
    env = {**os.environ, "GATEWAY_PORT": str(g["port"]), "GATEWAY_HOST": "0.0.0.0", "GATEWAY_SUBMIT": "1",
           "CONFIRMATIONS": "1", "PYTHONUNBUFFERED": "1", "CHAIN_ID": str(CFG["chain_id"]), **g["env"]}
    if CFG["rpc_url"]:
        env["RPC_URL"] = CFG["rpc_url"]
    if g["code"] == "v2":
        env.update({"PAYMENT_CHANNEL_ADDRESS": V2_CONTRACT, "MERCHANT_ADDRESS": ch["legacy_merchant"]})
    else:
        env.update({"PAYMENT_CHANNEL_ADDRESS": V3_CONTRACT, "GATEWAY_POLICY": "1", "GATEWAY_SERVICE_PROFILE": PROFILE})
        if CFG["merchant_address"]:
            env["MERCHANT_ADDRESS"] = CFG["merchant_address"]
    return env


def start() -> None:
    ch = channels()
    STATE_DIR.mkdir(exist_ok=True)
    pids = {}
    for v, g in GATEWAYS.items():
        repo = V2_WORKTREE if g["code"] == "v2" else REPO_ROOT
        if g["code"] == "v2" and not (V2_WORKTREE / "scripts" / "gateway_serve.py").exists():
            raise SystemExit(f"no results-v2 worktree at {V2_WORKTREE}")
        cmd = [sys.executable, str(repo / "scripts" / "gateway_serve.py"), "--env-file", str(REPO_ROOT / ".env"),
               "--port", str(g["port"])]
        log = open(STATE_DIR / f"gateway-{v}.log", "w", encoding="utf-8")
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED | NEW_PROCESS_GROUP
        p = subprocess.Popen(cmd, cwd=repo, env=gateway_env(v, ch), stdout=log, stderr=subprocess.STDOUT,
                             creationflags=flags)
        pids[v] = p.pid
        print(f"  {v}: pid {p.pid}  {g['scheme']}://0.0.0.0:{g['port']}  ({g['code']})  log {log.name}")
    (STATE_DIR / "pids.json").write_text(json.dumps(pids), encoding="utf-8")
    time.sleep(8)
    status()


def status() -> bool:
    from shared.tls import get_json

    ok = True
    for v, g in GATEWAYS.items():
        url = f"{g['scheme']}://127.0.0.1:{g['port']}/health"
        try:
            h = get_json(url, timeout=15)
            link = h.get("merchantLink") or {}
            print(f"  {v}: {h.get('status'):<9} contract {h.get('paymentChannel')}  submit {h.get('submit')}  "
                  f"merchant link {link.get('tls', '-')}")
            ok &= h.get("status") == "ok"
        except Exception as exc:  # noqa: BLE001
            print(f"  {v}: DOWN ({type(exc).__name__})")
            ok = False
    return ok


def stop() -> None:
    f = STATE_DIR / "pids.json"
    if not f.exists():
        print("  nothing recorded")
        return
    for v, pid in json.loads(f.read_text(encoding="utf-8")).items():
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt" else ["kill", str(pid)],
                           capture_output=True, text=True)
        print(f"  {v}: pid {pid} {'stopped' if r.returncode == 0 else 'not running'}")
    f.unlink()


# --- provision: the day's channels -------------------------------------------------------------

V2_OPEN_ABI = [
    {"type": "function", "name": "open", "stateMutability": "payable",
     "inputs": [{"name": "device", "type": "address"}, {"name": "gateway", "type": "address"},
                {"name": "merchant", "type": "address"}], "outputs": [{"name": "channel", "type": "address"}]},
    {"type": "event", "name": "ChannelOpened", "anonymous": False,
     "inputs": [{"name": "channel", "type": "address", "indexed": True},
                {"name": "device", "type": "address", "indexed": True},
                {"name": "gateway", "type": "address", "indexed": False},
                {"name": "merchant", "type": "address", "indexed": False},
                {"name": "deposit", "type": "uint256", "indexed": False}]},
]

DEPOSITS = {  # wei; scaled price 1.4e12 wei/kWh, <= ~1e11 per 2-4 s tick, x1.5 margin
    "V1": 10**13, "V2": 10**13, "V3": 3 * 10**13, "E3v3": 2 * 10**13,  # V3 also: default WiFi + coincurve
    "V0": 2 * 10**13, "E3v2": 2 * 10**13,
}


def provision(legacy_merchant: str, device: str) -> None:
    from eth_account import Account
    from web3 import Web3
    from web3.logs import DISCARD

    from scripts.e2e_m1 import load_env
    from scripts.m2_setup import consent_deadline, load_artifact, merchant_consent, open_channel, send
    from shared.envcheck import env_address

    env = load_env(REPO_ROOT / ".env")
    if CFG["rpc_url"]:
        env["RPC_URL"] = CFG["rpc_url"]
    if CFG["merchant_https"]:
        env["MERCHANT_URL"] = CFG["merchant_https"]
    chain_id = int(CFG["chain_id"])
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    if w3.eth.chain_id != chain_id:
        raise SystemExit(f"RPC is chain {w3.eth.chain_id}, config says {chain_id}")
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"])
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"])
    payout = Web3.to_checksum_address(CFG["payout"]) if CFG["payout"] else env_address(env, "PAYOUT_ADDRESS")
    device = Web3.to_checksum_address(device)
    legacy_merchant = Web3.to_checksum_address(legacy_merchant)
    abi, _ = load_artifact()
    v3 = w3.eth.contract(address=V3_CONTRACT, abi=abi)
    v2 = w3.eth.contract(address=V2_CONTRACT, abi=V2_OPEN_ABI)
    out: dict[str, Any] = {"device": device, "gateway": gateway.address, "legacy_merchant": legacy_merchant,
                           "v2_contract": V2_CONTRACT, "v3_contract": V3_CONTRACT, "payout": payout,
                           "opened_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "channels": {}, "txs": {}}
    for name in ("V1", "V2", "V3", "E3v3"):
        merchant, consent, deadline = merchant_consent(
            env, device=device, gateway=gateway.address, payout=payout, chain_id=chain_id, contract=V3_CONTRACT,
            deadline=consent_deadline(w3, 3600))
        out["channels"][name] = open_channel(w3, v3, funder, device, gateway.address, merchant, DEPOSITS[name],
                                             payout, consent, deadline)
    for name in ("V0", "E3v2"):
        receipt = send(w3, funder, v2.functions.open(device, gateway.address, legacy_merchant), f"open {name} (v2)",
                       value=DEPOSITS[name])
        out["channels"][name] = v2.events.ChannelOpened().process_receipt(receipt, errors=DISCARD)[0]["args"]["channel"]
        out["txs"][name] = receipt["transactionHash"].hex()
    CHANNELS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHANNELS_FILE.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out["channels"], indent=2))


OVERLAY_FLAGS = {
    "V1": {"ALLOW_PLAINTEXT_HTTP": "1", "VERIFY_RECEIPTS": "0"},
    "V2": {"VERIFY_RECEIPTS": "0"},
    "V3": {"VERIFY_RECEIPTS": "1"},
}


def pi_config(v0_channel_key: str = "V0") -> None:
    """Write the Pi's per-variant overlays (~/iotpay/.env.e2.*: no secrets) and point the V0
    config (~/iotpay-v2/.env, which also holds the legacy merchant key) at this run's chain."""
    import shlex

    from experiments.runner import ssh

    ch = channels()
    ip = CFG["gateway_ip"]
    for name, gw in (("V1", "V1"), ("V2", "V2"), ("V3", "V3"), ("E3v3", "V3")):
        g = GATEWAYS[gw]
        lines = {"GATEWAY_URL": f"{g['scheme']}://{ip}:{g['port']}", "CHANNEL_ADDRESS": ch["channels"][name],
                 "VERIFYING_CONTRACT": ch["v3_contract"], "CHAIN_ID": str(CFG["chain_id"]),
                 **OVERLAY_FLAGS[gw]}
        text = "".join(f"{k}={v}\n" for k, v in lines.items())
        ssh(f"cd ~/iotpay && umask 077 && printf {shlex.quote(text)} > .env.e2.{name}")
        print(f"  ~/iotpay/.env.e2.{name}: " + " ".join(f"{k}={v}" for k, v in lines.items()))
    v0 = {"GATEWAY_URL": f"http://{ip}:{GATEWAYS['V0']['port']}", "CHANNEL_ADDRESS": ch["channels"][v0_channel_key],
          "VERIFYING_CONTRACT": ch["v2_contract"], "CHAIN_ID": str(CFG["chain_id"])}
    for k, v in v0.items():  # replace-or-append, in place (the file also holds the legacy key)
        ssh(f"cd ~/iotpay-v2 && (grep -q '^{k}=' .env && sed -i 's|^{k}=.*|{k}={v}|' .env || echo '{k}={v}' >> .env)")
    print("  ~/iotpay-v2/.env (V0): " + " ".join(f"{k}={v}" for k, v in v0.items()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="E2 gateway stack (v3).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("provision")
    p.add_argument("--legacy-merchant", required=True, help="ADDRESS of the throwaway V0 merchant key (made on the Pi)")
    p.add_argument("--device", default="0x8E0EF096D41166B7E5585498E3b6dDe4C843FDA8")
    pc = sub.add_parser("pi-config")
    pc.add_argument("--v0-channel", default="V0", help="which channel V0's config uses (V0, or E3v2 for E3)")
    sub.add_parser("start")
    sub.add_parser("status")
    sub.add_parser("stop")
    a = ap.parse_args(argv)
    if a.cmd == "provision":
        provision(a.legacy_merchant, a.device)
    elif a.cmd == "pi-config":
        pi_config(a.v0_channel)
    elif a.cmd == "start":
        start()
    elif a.cmd == "status":
        return 0 if status() else 1
    else:
        stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
