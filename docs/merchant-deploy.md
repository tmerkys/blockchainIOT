# Merchant service deployment (v3 F3)

The merchant is its own process under its own Linux user on the Pi. It is the only
account that can read the merchant key. The device process (user `merkys`) cannot
read it, and neither machine's `.env` contains it. The gateway reaches the service
at `MERCHANT_URL`, and the service answers only allowlisted addresses (the
gateway). mTLS follows in F4.

**Never print the key.** Every command below moves it through a pipe or a file and
checks only counts, never values.

## 1. On the Pi (as `merkys`, with sudo): user, code, venv

The Pi must already be on the F3 commit (`~/magis` checked out). `/home/merkys` is
mode 700, so the service gets its own read-only copy of the code under `/opt`.

```bash
# 1a. system user: no login shell, no home of its own
sudo useradd --system --home-dir /opt/magis-merchant --no-create-home --shell /usr/sbin/nologin merchant

# 1b. code: root-owned, readable by group merchant only
sudo install -d -o root -g merchant -m 750 /opt/magis-merchant /opt/magis-merchant/app
sudo cp -r ~/magis/merchant ~/magis/shared ~/magis/config /opt/magis-merchant/app/
sudo chown -R root:merchant /opt/magis-merchant/app
sudo chmod -R u=rwX,g=rX,o= /opt/magis-merchant/app

# 1c. venv with pinned dependencies (needs internet once)
sudo python3 -m venv /opt/magis-merchant/venv
sudo /opt/magis-merchant/venv/bin/pip install -r ~/magis/deploy/merchant-requirements.txt
sudo chown -R root:merchant /opt/magis-merchant/venv
sudo chmod -R g+rX,o-rwx /opt/magis-merchant/venv
```

## 2. On the Pi: move the merchant key into the service's env file

```bash
# 2a. the env directory and file: merchant only (700 / 600)
sudo install -d -o merchant -g merchant -m 700 /etc/magis-merchant
sudo install -o merchant -g merchant -m 600 ~/magis/deploy/merchant.env.example /etc/magis-merchant/merchant.env

# 2b. replace the empty placeholder with the key from the device .env (via a pipe)
sudo sed -i '/^MERCHANT_PRIVATE_KEY=$/d' /etc/magis-merchant/merchant.env
grep '^MERCHANT_PRIVATE_KEY=' ~/magis/.env | sudo tee -a /etc/magis-merchant/merchant.env > /dev/null

# 2c. check WITHOUT printing it: must print 1
sudo grep -cE '^MERCHANT_PRIVATE_KEY=(0x)?[0-9a-fA-F]{64}$' /etc/magis-merchant/merchant.env

# 2d. only after 2c printed 1: remove it from every file the device user can read
sed -i '/^MERCHANT_PRIVATE_KEY=/d' ~/magis/.env
sed -i '/^MERCHANT_PRIVATE_KEY=/d' ~/magis/.env.bak-m4
grep -rlE '^MERCHANT_PRIVATE_KEY=.+' ~/magis --include='.env*'     # must print nothing

# 2e. the device now prices from the profile the merchant and gateway use
grep -q '^SERVICE_PROFILE=' ~/magis/.env || echo 'SERVICE_PROFILE=ev_charging_scaled' >> ~/magis/.env
```

`MERCHANT_ALLOWED_IPS` must hold real IPs or CIDRs (comma-separated). The service
refuses to start on anything else, e.g. a leftover placeholder; check
`sudo journalctl -u magis-merchant -n 20` if it does not come up.

Check the other values in `/etc/magis-merchant/merchant.env` with
`sudo -u merchant cat` *only if you are alone at the screen*, or edit them with
`sudo nano`. They are: payout `0x2474…61d5`, chain 84532, contract
`0xA389…6ad8`, profile `ev_charging_scaled`, allowed IP `192.168.32.54` (the
gateway PC).

## 3. On the Pi: systemd

```bash
sudo cp ~/magis/deploy/merchant.service /etc/systemd/system/magis-merchant.service
sudo systemctl daemon-reload
sudo systemctl enable --now magis-merchant
systemctl status magis-merchant --no-pager
sudo journalctl -u magis-merchant -n 30 --no-pager
```

## 4. Verify

```bash
# on the Pi: the device user cannot read the key (expect "Permission denied")
cat /etc/magis-merchant/merchant.env
ls -l /etc/magis-merchant/merchant.env     # -rw------- merchant merchant

# on the Pi: not allowlisted, so expect HTTP 403
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8100/health

# on the gateway PC: allowlisted, so expect {"status":"ok",...} with no key in it
curl -s http://192.168.32.65:8100/health
```

## 5. On the gateway PC

```bash
# .env: point the gateway at the merchant service (MERCHANT_ADDRESS stays as it is)
grep -q '^MERCHANT_URL=' .env || echo 'MERCHANT_URL=http://192.168.32.65:8100' >> .env
grep -n '^MERCHANT_URL=' .env                               # must print the line

# the key leaves the PC env files (keep ONE copy only for the collusion simulation)
grep '^MERCHANT_PRIVATE_KEY=' .env > .env.attack-sim        # scripts/h2_live.py only
sed -i '/^MERCHANT_PRIVATE_KEY=/d' .env .env.sepolia
grep -lE '^MERCHANT_PRIVATE_KEY=.+' .env .env.sepolia       # must print nothing
```

`.env.anvil` holds anvil's public development keys, which are not a secret; it may
keep them for local tests.

## Updating the code later

```bash
sudo rm -rf /opt/magis-merchant/app/{merchant,shared,config}
sudo cp -r ~/magis/merchant ~/magis/shared ~/magis/config /opt/magis-merchant/app/
sudo chown -R root:merchant /opt/magis-merchant/app && sudo chmod -R u=rwX,g=rX,o= /opt/magis-merchant/app
sudo systemctl restart magis-merchant
```

## Changing the contract

The merchant signs for one deployment (`MERCHANT_VERIFYING_CONTRACT`). After a new
deploy, update that line (`sudo nano /etc/magis-merchant/merchant.env`) and
`sudo systemctl restart magis-merchant` before opening channels.
`scripts/m2_setup.py` refuses consent signed for a different contract.

## F4: TLS on every link (after the F4 commit is on the Pi)

TLS 1.3 everywhere. Device → gateway: TLS, with optional mTLS. Gateway → merchant: **mTLS**, so the
merchant requires the gateway's client certificate on top of the IP allowlist. Clients trust only the
project CA. Plain HTTP works only with an explicit legacy flag; there is no fallback.

### F4.1 On the gateway PC (Git Bash, repo root): make the CA and certificates

```bash
bash scripts/make_certs.sh --gateway-ip 192.168.32.54 --merchant-ip 192.168.32.65
ls -l certs/            # certs/ is gitignored; ca.key never leaves this PC
# Windows: chmod 600 has no effect on NTFS. Restrict the keys to your own account (PowerShell):
#   icacls certs\*.key /inheritance:r /grant:r "$env:USERNAME:(R,W)" /grant:r "SYSTEM:(F)"
# and check: (Get-Acl certs\ca.key).Access | ft IdentityReference,FileSystemRights
git status --short certs/   # must print nothing
```

### F4.2 Copy to the Pi (only what each side needs; never ca.key)

```bash
ssh magis-pi 'mkdir -p ~/magis/certs && chmod 700 ~/magis/certs'
scp certs/ca.pem magis-pi:~/magis/certs/ca.pem                       # device trust anchor
scp certs/ca.pem certs/merchant.pem certs/merchant.key magis-pi:/tmp/ # for the merchant service
# optional device mTLS: scp certs/device-client.pem certs/device-client.key magis-pi:~/magis/certs/
```

### F4.3 On the Pi: install the merchant's TLS files (merchant only) and the new code

```bash
sudo install -d -o merchant -g merchant -m 700 /etc/magis-merchant/tls
sudo install -o merchant -g merchant -m 644 /tmp/ca.pem       /etc/magis-merchant/tls/ca.pem
sudo install -o merchant -g merchant -m 644 /tmp/merchant.pem /etc/magis-merchant/tls/merchant.pem
sudo install -o merchant -g merchant -m 600 /tmp/merchant.key /etc/magis-merchant/tls/merchant.key
shred -u /tmp/merchant.key && rm -f /tmp/merchant.pem /tmp/ca.pem

# new code + the unit's new ExecStart (python -m merchant.serve: TLS + mTLS)
sudo rm -rf /opt/magis-merchant/app/{merchant,shared,config}
sudo cp -r ~/magis/merchant ~/magis/shared ~/magis/config /opt/magis-merchant/app/
sudo chown -R root:merchant /opt/magis-merchant/app && sudo chmod -R u=rwX,g=rX,o= /opt/magis-merchant/app
sudo cp ~/magis/deploy/merchant.service /etc/systemd/system/magis-merchant.service
sudo systemctl daemon-reload && sudo systemctl restart magis-merchant
sudo journalctl -u magis-merchant -n 20 --no-pager    # expect: Uvicorn running on https://0.0.0.0:8100

# device: talk TLS to the gateway, trusting only the project CA
sed -i 's|^GATEWAY_URL=http://|GATEWAY_URL=https://|' ~/magis/.env
grep -q '^DEVICE_TLS_CA=' ~/magis/.env || echo "DEVICE_TLS_CA=$HOME/magis/certs/ca.pem" >> ~/magis/.env
grep -nE '^(GATEWAY_URL|DEVICE_TLS_CA)=' ~/magis/.env
```

The merchant's TLS paths are the defaults in `merchant/serve.py`; they are also listed in
`deploy/merchant.env.example` if you want them explicit in `/etc/magis-merchant/merchant.env`.

### F4.4 On the gateway PC: point at the merchant over https, serve TLS

```bash
sed -i 's|^MERCHANT_URL=http://|MERCHANT_URL=https://|' .env
grep -n '^MERCHANT_URL=' .env                          # https://192.168.32.65:8100
python scripts/gateway_serve.py                        # prints: gateway https://0.0.0.0:8000 (device link: tls)
#   add --mtls to require the device's client certificate (then set DEVICE_TLS_CERT/KEY on the Pi)
```

`MERCHANT_TLS_CA`, `GATEWAY_CLIENT_CERT` and `GATEWAY_CLIENT_KEY` default to `certs/ca.pem`,
`certs/gateway-client.pem` and `certs/gateway-client.key`.

### F4.5 Verify

```bash
# from the PC: the merchant answers only with the gateway's client certificate
curl -s --cacert certs/ca.pem --cert certs/gateway-client.pem --key certs/gateway-client.key https://192.168.32.65:8100/health
curl -s --cacert certs/ca.pem https://192.168.32.65:8100/health ; echo " exit=$?"      # handshake refused (no client cert)
curl -s http://192.168.32.65:8100/health ; echo " exit=$?"                             # refused (plain HTTP)
# the gateway reports its merchant link
curl -s --cacert certs/ca.pem https://127.0.0.1:8000/health | python -c "import json,sys; print(json.load(sys.stdin)['merchantLink'])"
```

Rotating: delete `certs/ca.key` deliberately (the script refuses to overwrite a CA), rerun F4.1–F4.4.
