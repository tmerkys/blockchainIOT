"""v3.1 G4 stack: the profile gateways side by side, one per gateway + merchant-role pair.

    python experiments/p1_stack.py start | status | stop
    python experiments/p1_stack.py pi-config            # the Pi's per-pair overlays (~/iotpay/.env.g4.<pair>)
    python experiments/p1_stack.py sync-pi              # PC tree -> Pi (bundle + uncommitted files), sha check
    python experiments/p1_stack.py check --block P1     # the pre-flight checklist of docs/experiment-day-v3_1.md §6

  pair         profile (id in every CSV row)  gateway (PC)  merchant role (Pi)                  role
  ev           ev_charging_scaled             :8020         iotpay-merchant            :8100     charger operator
  toll         toll_scaled                    :8021         iotpay-merchant@toll       :8110     toll operator
  sensor       sensor_data_scaled (D1)        :8022         iotpay-merchant@sensor     :8120     the sensor (seller-first)
  agent        agent_compute_scaled (D1)      :8023         iotpay-merchant@agent      :8130     edge server
  sensorfault  sensor_data_scaled             :8024         iotpay-merchant@sensorfault :8121    DISHONEST sensor (D2, P3 only)

Every gateway reads the one repo `.env` (keys stay there) plus per-pair overrides; the merchant
address of each pair comes from that merchant's own /health over the gateway's mTLS client
(addresses are public; the merchant keys never leave the Pi). Only one pair is used at a time;
every CSV row lists the idle pairs.

A dry run sets G4_CONFIG to a JSON file overriding CFG (anvil RPC + chain id, its contract,
local merchants on plain HTTP, another channels file, no Pi merchant services).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

STATE_DIR = Path(tempfile.gettempdir()) / "iotpay-g4"
RESULTS = REPO_ROOT / "experiments" / "results"

CFG: dict[str, Any] = {
    "mode": "live",
    "rpc_url": None,  # None = the repo .env's RPC_URL
    "chain_id": 84532,
    "v3_contract": "0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8",
    "merchant_host": "192.168.32.65",  # the Pi
    "merchant_plain_http": False,
    "merchant_location": "pi_separate_process",
    "gateway_ip": "192.168.32.54",  # the PC, as the Pi reaches it
    "channels_file": str(RESULTS / "v3_1_channels.json"),
    "overlay_prefix": ".env.g4",
    "expect_iface": "wlan0",
}
if os.environ.get("G4_CONFIG"):
    CFG.update(json.loads(Path(os.environ["G4_CONFIG"]).read_text(encoding="utf-8")))

PAIRS: dict[str, dict[str, Any]] = {
    "ev": {"profile": "ev_charging_scaled", "port": 8020, "merchant_port": 8100, "unit": "iotpay-merchant"},
    "toll": {"profile": "toll_scaled", "port": 8021, "merchant_port": 8110, "unit": "iotpay-merchant@toll"},
    "sensor": {"profile": "sensor_data_scaled", "port": 8022, "merchant_port": 8120, "unit": "iotpay-merchant@sensor"},
    "agent": {"profile": "agent_compute_scaled", "port": 8023, "merchant_port": 8130, "unit": "iotpay-merchant@agent"},
    "sensorfault": {"profile": "sensor_data_scaled", "port": 8024, "merchant_port": 8121,
                    "unit": "iotpay-merchant@sensorfault"},
    # P3 "attestor agrees" (author, 2026-12-02): attestors whose own meter runs at the trial's rate
    # (MERCHANT_RATE_SWITCH=1), on THIS PC, plain HTTP on 127.0.0.1, throwaway keys
    # (experiments/rate_attestors.py); never on the Pi. merchant_location = pc_rate_attestor.
    "tollrate": {"profile": "toll_scaled", "port": 8025, "merchant_port": 8111, "unit": None, "pc_local": True},
    "agentrate": {"profile": "agent_compute_scaled", "port": 8026, "merchant_port": 8131, "unit": None,
                  "pc_local": True},
}
PC_LOCATION = "pc_rate_attestor"


def plain(pair: str) -> bool:
    return bool(CFG["merchant_plain_http"] or PAIRS[pair].get("pc_local"))
PI_REPO = "~/iotpay"
SYNC_DIRS = ("device", "shared", "config", "merchant", "experiments", "gateway", "deploy", "scripts")
HASHED = ("device", "shared", "config", "merchant")  # the code that runs on the Pi


def say(msg: str) -> None:
    print(msg, flush=True)


def merchant_url(pair: str) -> str:
    scheme = "http" if plain(pair) else "https"
    host = "127.0.0.1" if PAIRS[pair].get("pc_local") else CFG["merchant_host"]
    return f"{scheme}://{host}:{PAIRS[pair]['merchant_port']}"


def merchant_client(pair: str):
    from gateway.merchant_client import MerchantClient

    certs = REPO_ROOT / "certs"
    return MerchantClient.from_config(merchant_url(pair), ca=str(certs / "ca.pem"),
                                      cert=str(certs / "gateway-client.pem"), key=str(certs / "gateway-client.key"),
                                      allow_plain=plain(pair))


def merchant_health(pair: str) -> dict[str, Any]:
    mc = merchant_client(pair)
    r = mc.session.get(f"{merchant_url(pair)}/health", timeout=15)
    r.raise_for_status()
    return r.json()


def merchant_post(pair: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    mc = merchant_client(pair)
    r = mc.session.post(f"{merchant_url(pair)}{path}", json=body, timeout=15)
    if r.status_code != 200:
        raise SystemExit(f"{pair} {path}: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def idle_pairs(active: str, used: tuple[str, ...] | None = None) -> str:
    """The OTHER gateway pairs running right now (from the stack's state), '|'-joined."""
    if used is None:
        f = STATE_DIR / "state.json"
        used = tuple(json.loads(f.read_text(encoding="utf-8"))["pids"]) if f.exists() else tuple(PAIRS)
    return "|".join(p for p in used if p != active)


def env_file() -> dict[str, str]:
    from scripts.e2e_m1 import load_env

    env = load_env(REPO_ROOT / ".env")
    if CFG["rpc_url"]:
        env["RPC_URL"] = CFG["rpc_url"]
    return env


# --- gateways ----------------------------------------------------------------------------------


def gateway_env(pair: str, merchant_address: str) -> dict[str, str]:
    p = PAIRS[pair]
    env = {**os.environ, "GATEWAY_PORT": str(p["port"]), "GATEWAY_HOST": "0.0.0.0", "GATEWAY_SUBMIT": "1",
           "CONFIRMATIONS": "1", "PYTHONUNBUFFERED": "1", "CHAIN_ID": str(CFG["chain_id"]),
           "PAYMENT_CHANNEL_ADDRESS": CFG["v3_contract"], "GATEWAY_POLICY": "1",
           "GATEWAY_SERVICE_PROFILE": p["profile"], "GATEWAY_RECEIPTS": "1", "GATEWAY_PIPELINE": "0",
           "MERCHANT_URL": merchant_url(pair), "MERCHANT_ADDRESS": merchant_address}
    if CFG["rpc_url"]:
        env["RPC_URL"] = CFG["rpc_url"]
    if plain(pair):
        env["GATEWAY_MERCHANT_PLAIN_HTTP"] = "1"
    return env


def start(pairs: list[str]) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    f = STATE_DIR / "state.json"  # merge: pairs may be started in two steps (P3 rate pairs later)
    state: dict[str, Any] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"pids": {}, "merchants": {}}
    if set(pairs) & set(state["pids"]):
        raise SystemExit(f"already started: {sorted(set(pairs) & set(state['pids']))}; stop first")
    for pair in pairs:
        h = merchant_health(pair)
        want = PAIRS[pair]["profile"]
        if h["profile"] != want or int(h["chainId"]) != int(CFG["chain_id"]) or \
                h["verifyingContract"].lower() != CFG["v3_contract"].lower():
            raise SystemExit(f"{pair}: merchant serves {h['profile']} / chain {h['chainId']} / {h['verifyingContract']}, "
                             f"expected {want} / {CFG['chain_id']} / {CFG['v3_contract']}")
        if bool(h.get("sensorFault")) != (pair == "sensorfault"):
            raise SystemExit(f"{pair}: merchant sensorFault={h.get('sensorFault')}; only sensorfault may have it")
        if bool(h.get("rateSwitch")) != bool(PAIRS[pair].get("pc_local")):
            raise SystemExit(f"{pair}: merchant rateSwitch={h.get('rateSwitch')}; only the PC-local pairs may have it")
        if PAIRS[pair].get("pc_local") and h["location"] != PC_LOCATION:
            raise SystemExit(f"{pair}: location {h['location']!r}, expected {PC_LOCATION!r}")
        state["merchants"][pair] = {"address": h["merchant"], "payout": h["payout"], "location": h["location"]}
        log = open(STATE_DIR / f"gateway-{pair}.log", "w", encoding="utf-8")
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
        p = subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts" / "gateway_serve.py"), "--env-file",
                              str(REPO_ROOT / ".env"), "--port", str(PAIRS[pair]["port"])], cwd=REPO_ROOT,
                             env=gateway_env(pair, h["merchant"]), stdout=log, stderr=subprocess.STDOUT,
                             creationflags=flags)
        state["pids"][pair] = p.pid
        say(f"  {pair:12} pid {p.pid}  :{PAIRS[pair]['port']}  {PAIRS[pair]['profile']}  merchant {h['merchant']}")
    (STATE_DIR / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    time.sleep(10)
    status(pairs)


def merchants() -> dict[str, Any]:
    f = STATE_DIR / "state.json"
    if not f.exists():
        raise SystemExit("gateways not started (no state)")
    return json.loads(f.read_text(encoding="utf-8"))["merchants"]


def status(pairs: list[str] | None = None) -> dict[str, Any]:
    from shared.tls import get_json

    out, ok = {}, True
    if pairs is None:
        f = STATE_DIR / "state.json"
        pairs = list(json.loads(f.read_text(encoding="utf-8"))["pids"]) if f.exists() else list(PAIRS)
    for pair in pairs:
        try:
            h = get_json(f"https://127.0.0.1:{PAIRS[pair]['port']}/health", timeout=15)
            link = h.get("merchantLink") or {}
            out[pair] = {"status": h.get("status"), "contract": h.get("paymentChannel"), "submit": h.get("submit"),
                         "merchantLink": link.get("tls"), "rpcHost": h.get("rpcHost")}
            ok &= h.get("status") == "ok" and bool(h.get("submit"))
        except Exception as exc:  # noqa: BLE001
            out[pair] = {"status": f"DOWN ({type(exc).__name__})"}
            ok = False
        say(f"  {pair:12} {out[pair]}")
    out["_ok"] = ok
    return out


def stop() -> None:
    f = STATE_DIR / "state.json"
    if not f.exists():
        say("  nothing recorded")
        return
    for pair, pid in json.loads(f.read_text(encoding="utf-8"))["pids"].items():
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt" else ["kill", str(pid)],
                           capture_output=True, text=True)
        say(f"  {pair}: pid {pid} {'stopped' if r.returncode == 0 else 'not running'}")
    f.unlink()


# --- channels ------------------------------------------------------------------------------------


def load_channels() -> dict[str, Any]:
    f = Path(CFG["channels_file"])
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"blocks": {}}


def save_channels(d: dict[str, Any]) -> None:
    Path(CFG["channels_file"]).write_text(json.dumps(d, indent=2), encoding="utf-8")


def open_channels(block: str, wanted: list[tuple[str, int, str]], max_spend: int) -> list[dict[str, Any]]:
    """Open one v3 channel per (pair, deposit_wei, label). Records each in the channels file right after
    it is mined (addresses, txs, fees only). Stops before an open that would pass `max_spend`
    (fees + deposits, wei)."""
    from eth_account import Account
    from web3 import Web3
    from web3.logs import DISCARD

    from scripts.m2_setup import consent_deadline, load_artifact, merchant_consent, send
    from shared.envcheck import env_address

    env = env_file()
    w3 = Web3(Web3.HTTPProvider(env["RPC_URL"], request_kwargs={"timeout": 30}))
    if w3.eth.chain_id != int(CFG["chain_id"]):
        raise SystemExit(f"RPC is chain {w3.eth.chain_id}, config says {CFG['chain_id']}")
    funder = Account.from_key(env["FUNDER_PRIVATE_KEY"])
    gateway = Account.from_key(env["GATEWAY_PRIVATE_KEY"])
    device = env_address(env, "DEVICE_ADDRESS")
    payout = env_address(env, "PAYOUT_ADDRESS")
    abi, _ = load_artifact()
    v3 = w3.eth.contract(address=CFG["v3_contract"], abi=abi)
    data = load_channels()
    blk = data["blocks"].setdefault(block, {"channels": []})
    bal0 = w3.eth.get_balance(funder.address)
    blk.setdefault("funder_balance_before", bal0)
    spent, done = 0, []
    for pair, deposit, label in wanted:
        worst = max([c["fee_wei"] for c in done] + [0]) + deposit
        if done and spent + worst > max_spend:
            say(f"  budget: the next open would pass --max-spend-wei {max_spend} (spent {spent}); stopping")
            break
        e = {**env, "MERCHANT_URL": merchant_url(pair)}
        if plain(pair):
            e["GATEWAY_MERCHANT_PLAIN_HTTP"] = "1"
        merchant, consent, deadline = merchant_consent(e, device=device, gateway=gateway.address, payout=payout,
                                                       chain_id=int(CFG["chain_id"]), contract=CFG["v3_contract"],
                                                       deadline=consent_deadline(w3, 3600))
        rc = send(w3, funder, v3.functions.open(device, gateway.address, merchant, payout, deadline, bytes(consent)),
                  f"open {block} {label}", value=deposit)
        ev = v3.events.ChannelOpened().process_receipt(rc, errors=DISCARD)[0]["args"]
        l1 = rc.get("l1Fee") or 0
        l1 = int(l1, 0) if isinstance(l1, str) else int(l1)
        fee = rc["gasUsed"] * rc["effectiveGasPrice"] + l1
        spent += fee + deposit
        rec = {"pair": pair, "profile": PAIRS[pair]["profile"], "label": label, "channel": ev["channel"],
               "merchant": merchant, "deposit_wei": deposit, "open_tx": rc["transactionHash"].hex(),
               "gasUsed": rc["gasUsed"], "effectiveGasPrice": rc["effectiveGasPrice"], "l1Fee": l1, "fee_wei": fee,
               "opened_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        blk["channels"].append(rec)
        done.append(rec)
        save_channels(data)
        say(f"  opened {pair:12} {label:28} {ev['channel']}  deposit {deposit}  fee {fee}")
    blk["funder_balance_after"] = w3.eth.get_balance(funder.address)
    save_channels(data)
    return done


# --- the Pi --------------------------------------------------------------------------------------


def ssh(cmd: str, timeout: float = 60) -> str:
    from experiments.runner import ssh as _ssh

    return _ssh(cmd, timeout=timeout)


def pi_config() -> None:
    env = env_file()
    ms = merchants()
    for pair, p in PAIRS.items():
        if pair not in ms:
            continue
        lines = {"GATEWAY_URL": f"https://{CFG['gateway_ip']}:{p['port']}", "VERIFYING_CONTRACT": CFG["v3_contract"],
                 "CHAIN_ID": str(CFG["chain_id"]), "SERVICE_PROFILE": p["profile"], "VERIFY_RECEIPTS": "1",
                 "PRICE_WEI_PER_KWH": "", "GATEWAY_ADDRESS": env.get("GATEWAY_ADDRESS", "")}
        if pair.startswith("sensor"):
            lines["SENSOR_ADDRESS"] = ms[pair]["address"]
        text = "".join(f"{k}={v}\n" for k, v in lines.items())
        ssh(f"cd {PI_REPO} && umask 077 && printf {shlex.quote(text)} > {CFG['overlay_prefix']}.{pair}")
        say(f"  ~/iotpay/{CFG['overlay_prefix']}.{pair}: " + " ".join(f"{k}={v}" for k, v in lines.items()))


def tree_sha(root: Path, dirs: tuple[str, ...] = HASHED) -> str:
    """sha256 over the Pi-side code, line endings normalised (the PC checkout is CRLF)."""
    h = hashlib.sha256()
    for d in dirs:
        for f in sorted((root / d).rglob("*"), key=lambda x: x.relative_to(root).as_posix()):
            if f.is_file() and f.suffix in (".py", ".json") and "__pycache__" not in f.parts and \
                    "keystore" not in f.parts and not f.name.startswith("test_"):
                h.update(str(f.relative_to(root)).replace("\\", "/").encode())
                h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


PI_SHA = ("cd ~/iotpay && ./venv/bin/python -c \"import hashlib,pathlib;r=pathlib.Path('.');h=hashlib.sha256()\n"
          "for d in {dirs}:\n"
          " for f in sorted((r/d).rglob('*'),key=lambda x:x.as_posix()):\n"
          "  if f.is_file() and f.suffix in ('.py','.json') and '__pycache__' not in f.parts and 'keystore' not in f.parts and not f.name.startswith('test_'):\n"
          "   h.update(str(f.relative_to(r)).encode()); h.update(f.read_bytes().replace(b'\\r\\n',b'\\n'))\n"
          "print(h.hexdigest()[:16])\"")


def pi_sha() -> str:
    return ssh(PI_SHA.format(dirs=repr(HASHED))).strip()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()


def sync_pi() -> None:
    """Bring the Pi to the PC's HEAD (git bundle, as on 2026-10-14; nothing is pushed), then copy the
    uncommitted files (LF line endings), and compare the code hash on both machines."""
    head = git("rev-parse", "HEAD")
    branch = git("branch", "--show-current")
    with tempfile.TemporaryDirectory() as td:
        b = Path(td) / "g4.bundle"
        subprocess.run(["git", "bundle", "create", str(b), branch], cwd=REPO_ROOT, check=True, capture_output=True)
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", str(b), "iotpay-pi:/tmp/g4.bundle"], check=True)
    # untracked Pi files that the new commit tracks would block the checkout: move them aside (kept)
    # The Pi's tracked-file changes are the previous sync's copies of then-uncommitted PC files; once
    # the author commits them, checkout refuses to overwrite them. Stash (recoverable), never discard.
    ssh(f"cd {PI_REPO} && git fetch -q /tmp/g4.bundle {branch}:refs/remotes/bundle/{branch} && "
        f"{{ git diff --quiet || git stash push -q -m \"g4 sync-pi $(date -u +%Y%m%dT%H%M%SZ)\"; }} && "
        f"mkdir -p ~/pi_untracked_backup && for f in $(git ls-files --others --exclude-standard); do "
        f"if git cat-file -e refs/remotes/bundle/{branch}:$f 2>/dev/null; then "
        f"mkdir -p ~/pi_untracked_backup/$(dirname $f) && mv $f ~/pi_untracked_backup/$f; fi; done && "
        f"git checkout -q -B {branch} refs/remotes/bundle/{branch} && git rev-parse HEAD", timeout=120)
    pi_head = ssh(f"cd {PI_REPO} && git rev-parse HEAD").strip()
    if pi_head != head:
        raise SystemExit(f"Pi HEAD {pi_head[:7]} != PC HEAD {head[:7]}")
    files = [f for f in git("ls-files", "-m", "-o", "--exclude-standard").splitlines()
             if f.split("/")[0] in SYNC_DIRS and not f.startswith(("experiments/results", "experiments/analysis"))]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for f in files:
            p = REPO_ROOT / f
            if not p.is_file():
                continue
            data = p.read_bytes().replace(b"\r\n", b"\n")
            ti = tarfile.TarInfo(f)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, int(time.time())
            tar.addfile(ti, io.BytesIO(data))
    from experiments.runner import ssh_argv

    r = subprocess.run(ssh_argv(f"cd {PI_REPO} && tar -xf -"), input=buf.getvalue(), capture_output=True, timeout=120)
    if r.returncode:
        raise SystemExit(f"tar on the Pi failed: {r.stderr[:300]!r}")
    a, b = tree_sha(REPO_ROOT), pi_sha()
    say(f"  Pi at {pi_head[:7]} + {len(files)} uncommitted files; code sha PC {a} Pi {b}")
    if a != b:
        raise SystemExit("code hash differs between PC and Pi")


def pi_conditions() -> dict[str, str]:
    ps = ssh('nmcli -g 802-11-wireless.powersave connection show "$(nmcli -g GENERAL.CONNECTION device show wlan0)"').strip()
    gov = "/".join(sorted(set(ssh("cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor").split())))
    return {"wifiPowersave": ps, "cpuGovernor": gov}


def code_ids() -> dict[str, str]:
    head = git("rev-parse", "--short", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no")) or bool(
        git("ls-files", "-o", "--exclude-standard", "--", *HASHED))
    pi_head = ssh(f"cd {PI_REPO} && git rev-parse --short HEAD").strip()
    sha = tree_sha(REPO_ROOT)
    return {"commit": head + ("-dirty" if dirty else ""), "piCommit": pi_head, "codeSha": sha}


def check(block: str, pairs: list[str], *, live: bool) -> bool:
    """The §6 pre-flight checklist; rule 11's cost check is preflight_v3_1.py (live only)."""
    res: dict[str, Any] = {"block": block, "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "mode": CFG["mode"]}
    ok = True

    def item(name: str, good: bool, value: Any) -> None:
        nonlocal ok
        ok &= bool(good)
        res[name] = {"ok": bool(good), "value": value}
        say(f"  [{'ok' if good else 'FAIL'}] {name}: {value}")

    ids = code_ids()
    pi_s = pi_sha()
    item("code", ids["codeSha"] == pi_s and ids["commit"].split("-")[0] == ids["piCommit"],
         {**ids, "piCodeSha": pi_s})
    cond = pi_conditions()
    item("governor", cond["cpuGovernor"] == "performance", cond["cpuGovernor"])
    item("wifi_powersave", cond["wifiPowersave"] in ("2", "disable"), cond["wifiPowersave"])
    qd = ssh("/usr/sbin/tc qdisc show dev wlan0").strip()
    item("tc_qdisc", "netem" not in qd, qd)
    route = ssh(f"ip route get {CFG['gateway_ip']}").strip()
    item("route_wlan0", f"dev {CFG['expect_iface']}" in route, route.splitlines()[0] if route else "")
    chrony = ssh("chronyc tracking | grep -E 'Reference ID|System time'").strip().replace("\n", "; ")
    item("chrony_pi", "Reference ID" in chrony, chrony)
    # PC <-> Pi offset, diagnostic only (latency_ms is measured on the Pi; the decomposition shifts
    # gateway marks by each row's clock_offset_ms; docs/measurements.md "Clock note")
    r = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "clock_probe.py"), "--samples", "30"],
                       cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    probe = next((json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")), None)
    item("clock_probe_pi_minus_pc_ms", probe is not None, probe)
    if live:
        units = " ".join(PAIRS[p]["unit"] for p in pairs if PAIRS[p]["unit"])
        act = ssh(f"systemctl is-active {units} || true").split()
        item("merchant_units", all(a == "active" for a in act), dict(zip(units.split(), act)))
    ms = {}
    for p in pairs:
        try:
            h = merchant_health(p)
            ms[p] = {"profile": h["profile"], "merchant": h["merchant"], "sensorFault": h.get("sensorFault", False),
                     "rateSwitch": h.get("rateSwitch", False), "location": h["location"]}
        except Exception as exc:  # noqa: BLE001
            ms[p] = f"DOWN {type(exc).__name__}"
    item("merchants_health", all(isinstance(v, dict) and v["profile"] == PAIRS[k]["profile"] for k, v in ms.items()), ms)
    st = status(pairs)
    item("gateways", st["_ok"] and all(st[p].get("merchantLink") in (("plain", "off") if plain(p) else ("mtls",))
                                       for p in pairs), {p: st[p] for p in pairs})
    if live:
        out = RESULTS / f"preflight_v3_1_{block}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
        r = subprocess.run([sys.executable, str(REPO_ROOT / "experiments" / "preflight_v3_1.py"), "--block", block,
                            "--json-out", str(out)], cwd=REPO_ROOT, capture_output=True, text=True)
        say(r.stdout.strip())
        item("rule11_cost", r.returncode == 0, out.name)
    res["ok"] = ok
    f = STATE_DIR / f"check_{block}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    STATE_DIR.mkdir(exist_ok=True)
    f.write_text(json.dumps(res, indent=2), encoding="utf-8")
    if live:
        (RESULTS / f"g4_check_{block}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json").write_text(
            json.dumps(res, indent=2), encoding="utf-8")
    say(f"  pre-flight {block}: {'PASS' if ok else 'FAIL'}")
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3.1 G4 gateway stack.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--pairs", default=",".join(PAIRS))
    sub.add_parser("status")
    sub.add_parser("stop")
    sub.add_parser("pi-config")
    sub.add_parser("sync-pi")
    c = sub.add_parser("check")
    c.add_argument("--block", required=True)
    c.add_argument("--pairs", default="ev,toll,sensor,agent")
    a = ap.parse_args(argv)
    if a.cmd == "start":
        start(a.pairs.split(","))
    elif a.cmd == "status":
        return 0 if status()["_ok"] else 1
    elif a.cmd == "stop":
        stop()
    elif a.cmd == "pi-config":
        pi_config()
    elif a.cmd == "sync-pi":
        sync_pi()
    else:
        return 0 if check(a.block, a.pairs.split(","), live=CFG["mode"] == "live") else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
