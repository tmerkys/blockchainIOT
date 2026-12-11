# Merchant service deployment (v3 F3)

The merchant is its own process under its own Linux user on the Pi. It is the only
account that can read the merchant key. The device process (user `<device-user>`) cannot
read it, and neither machine's `.env` contains it. The gateway reaches the service
at `MERCHANT_URL`, and the service answers only allowlisted addresses (the
gateway). mTLS follows in F4.

**Never print the key.** Every command below moves it through a pipe or a file and
checks only counts, never values.

## 1. On the Pi (as `<device-user>`, with sudo): user, code, venv

The Pi must already be on the F3 commit (`~/iotpay` checked out). `/home/<device-user>` is
mode 700, so the service gets its own read-only copy of the code under `/opt`.

```bash
# 1a. system user: no login shell, no home of its own
sudo useradd --system --home-dir /opt/iotpay-merchant --no-create-home --shell /usr/sbin/nologin merchant

# 1b. code: root-owned, readable by group merchant only
sudo install -d -o root -g merchant -m 750 /opt/iotpay-merchant /opt/iotpay-merchant/app
sudo cp -r ~/iotpay/merchant ~/iotpay/shared ~/iotpay/config /opt/iotpay-merchant/app/
sudo chown -R root:merchant /opt/iotpay-merchant/app
sudo chmod -R u=rwX,g=rX,o= /opt/iotpay-merchant/app

# 1c. venv with pinned dependencies (needs internet once)
sudo python3 -m venv /opt/iotpay-merchant/venv
sudo /opt/iotpay-merchant/venv/bin/pip install -r ~/iotpay/deploy/merchant-requirements.txt
sudo chown -R root:merchant /opt/iotpay-merchant/venv
sudo chmod -R g+rX,o-rwx /opt/iotpay-merchant/venv
```

## 2. On the Pi: move the merchant key into the service's env file

```bash
# 2a. the env directory and file: merchant only (700 / 600)
sudo install -d -o merchant -g merchant -m 700 /etc/iotpay-merchant
sudo install -o merchant -g merchant -m 600 ~/iotpay/deploy/merchant.env.example /etc/iotpay-merchant/merchant.env

# 2b. replace the empty placeholder with the key from the device .env (via a pipe)
sudo sed -i '/^MERCHANT_PRIVATE_KEY=$/d' /etc/iotpay-merchant/merchant.env
grep '^MERCHANT_PRIVATE_KEY=' ~/iotpay/.env | sudo tee -a /etc/iotpay-merchant/merchant.env > /dev/null

# 2c. check WITHOUT printing it: must print 1
sudo grep -cE '^MERCHANT_PRIVATE_KEY=(0x)?[0-9a-fA-F]{64}$' /etc/iotpay-merchant/merchant.env

# 2d. only after 2c printed 1: remove it from every file the device user can read
sed -i '/^MERCHANT_PRIVATE_KEY=/d' ~/iotpay/.env
sed -i '/^MERCHANT_PRIVATE_KEY=/d' ~/iotpay/.env.bak-m4
grep -rlE '^MERCHANT_PRIVATE_KEY=.+' ~/iotpay --include='.env*'     # must print nothing

# 2e. the device now prices from the profile the merchant and gateway use
grep -q '^SERVICE_PROFILE=' ~/iotpay/.env || echo 'SERVICE_PROFILE=ev_charging_scaled' >> ~/iotpay/.env
```

`MERCHANT_ALLOWED_IPS` must hold real IPs or CIDRs (comma-separated). The service
refuses to start on anything else, e.g. a leftover placeholder; check
`sudo journalctl -u iotpay-merchant -n 20` if it does not come up.

Check the other values in `/etc/iotpay-merchant/merchant.env` with
`sudo -u merchant cat` *only if you are alone at the screen*, or edit them with
`sudo nano`. They are: payout `0x2474…61d5`, chain 84532, contract
`0xA389…6ad8`, profile `ev_charging_scaled`, allowed IP `<GATEWAY_IP>` (the
gateway PC).

## 3. On the Pi: systemd

```bash
sudo cp ~/iotpay/deploy/merchant.service /etc/systemd/system/iotpay-merchant.service
sudo systemctl daemon-reload
sudo systemctl enable --now iotpay-merchant
systemctl status iotpay-merchant --no-pager
sudo journalctl -u iotpay-merchant -n 30 --no-pager
```

## 4. Verify

```bash
# on the Pi: the device user cannot read the key (expect "Permission denied")
cat /etc/iotpay-merchant/merchant.env
ls -l /etc/iotpay-merchant/merchant.env     # -rw------- merchant merchant

# on the Pi: not allowlisted, so expect HTTP 403
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8100/health

# on the gateway PC: allowlisted, so expect {"status":"ok",...} with no key in it
curl -s http://<PI_IP>:8100/health
```

## 5. On the gateway PC

```bash
# .env: point the gateway at the merchant service (MERCHANT_ADDRESS stays as it is)
grep -q '^MERCHANT_URL=' .env || echo 'MERCHANT_URL=http://<PI_IP>:8100' >> .env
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
sudo rm -rf /opt/iotpay-merchant/app/{merchant,shared,config}
sudo cp -r ~/iotpay/merchant ~/iotpay/shared ~/iotpay/config /opt/iotpay-merchant/app/
sudo chown -R root:merchant /opt/iotpay-merchant/app && sudo chmod -R u=rwX,g=rX,o= /opt/iotpay-merchant/app
sudo systemctl restart iotpay-merchant
```

## Changing the contract

The merchant signs for one deployment (`MERCHANT_VERIFYING_CONTRACT`). After a new
deploy, update that line (`sudo nano /etc/iotpay-merchant/merchant.env`) and
`sudo systemctl restart iotpay-merchant` before opening channels.
`scripts/m2_setup.py` refuses consent signed for a different contract.

## F4: TLS on every link (after the F4 commit is on the Pi)

TLS 1.3 everywhere. Device → gateway: TLS, with optional mTLS. Gateway → merchant: **mTLS**, so the
merchant requires the gateway's client certificate on top of the IP allowlist. Clients trust only the
project CA. Plain HTTP works only with an explicit legacy flag; there is no fallback.

### F4.1 On the gateway PC (Git Bash, repo root): make the CA and certificates

```bash
bash scripts/make_certs.sh --gateway-ip <GATEWAY_IP> --merchant-ip <PI_IP>
ls -l certs/            # certs/ is gitignored; ca.key never leaves this PC
# Windows: chmod 600 has no effect on NTFS. Restrict the keys to your own account (PowerShell):
#   icacls certs\*.key /inheritance:r /grant:r "$env:USERNAME:(R,W)" /grant:r "SYSTEM:(F)"
# and check: (Get-Acl certs\ca.key).Access | ft IdentityReference,FileSystemRights
git status --short certs/   # must print nothing
```

### F4.2 Copy to the Pi (only what each side needs; never ca.key)

```bash
ssh iotpay-pi 'mkdir -p ~/iotpay/certs && chmod 700 ~/iotpay/certs'
scp certs/ca.pem iotpay-pi:~/iotpay/certs/ca.pem                       # device trust anchor
scp certs/ca.pem certs/merchant.pem certs/merchant.key iotpay-pi:/tmp/ # for the merchant service
# optional device mTLS: scp certs/device-client.pem certs/device-client.key iotpay-pi:~/iotpay/certs/
```

### F4.3 On the Pi: install the merchant's TLS files (merchant only) and the new code

```bash
sudo install -d -o merchant -g merchant -m 700 /etc/iotpay-merchant/tls
sudo install -o merchant -g merchant -m 644 /tmp/ca.pem       /etc/iotpay-merchant/tls/ca.pem
sudo install -o merchant -g merchant -m 644 /tmp/merchant.pem /etc/iotpay-merchant/tls/merchant.pem
sudo install -o merchant -g merchant -m 600 /tmp/merchant.key /etc/iotpay-merchant/tls/merchant.key
shred -u /tmp/merchant.key && rm -f /tmp/merchant.pem /tmp/ca.pem

# new code + the unit's new ExecStart (python -m merchant.serve: TLS + mTLS)
sudo rm -rf /opt/iotpay-merchant/app/{merchant,shared,config}
sudo cp -r ~/iotpay/merchant ~/iotpay/shared ~/iotpay/config /opt/iotpay-merchant/app/
sudo chown -R root:merchant /opt/iotpay-merchant/app && sudo chmod -R u=rwX,g=rX,o= /opt/iotpay-merchant/app
sudo cp ~/iotpay/deploy/merchant.service /etc/systemd/system/iotpay-merchant.service
sudo systemctl daemon-reload && sudo systemctl restart iotpay-merchant
sudo journalctl -u iotpay-merchant -n 20 --no-pager    # expect: Uvicorn running on https://0.0.0.0:8100

# device: talk TLS to the gateway, trusting only the project CA
sed -i 's|^GATEWAY_URL=http://|GATEWAY_URL=https://|' ~/iotpay/.env
grep -q '^DEVICE_TLS_CA=' ~/iotpay/.env || echo "DEVICE_TLS_CA=$HOME/iotpay/certs/ca.pem" >> ~/iotpay/.env
grep -nE '^(GATEWAY_URL|DEVICE_TLS_CA)=' ~/iotpay/.env
```

The merchant's TLS paths are the defaults in `merchant/serve.py`; they are also listed in
`deploy/merchant.env.example` if you want them explicit in `/etc/iotpay-merchant/merchant.env`.

### F4.4 On the gateway PC: point at the merchant over https, serve TLS

```bash
sed -i 's|^MERCHANT_URL=http://|MERCHANT_URL=https://|' .env
grep -n '^MERCHANT_URL=' .env                          # https://<PI_IP>:8100
python scripts/gateway_serve.py                        # prints: gateway https://0.0.0.0:8000 (device link: tls)
#   add --mtls to require the device's client certificate (then set DEVICE_TLS_CERT/KEY on the Pi)
```

`MERCHANT_TLS_CA`, `GATEWAY_CLIENT_CERT` and `GATEWAY_CLIENT_KEY` default to `certs/ca.pem`,
`certs/gateway-client.pem` and `certs/gateway-client.key`.

### F4.5 Verify

```bash
# from the PC: the merchant answers only with the gateway's client certificate
curl -s --cacert certs/ca.pem --cert certs/gateway-client.pem --key certs/gateway-client.key https://<PI_IP>:8100/health
curl -s --cacert certs/ca.pem https://<PI_IP>:8100/health ; echo " exit=$?"      # handshake refused (no client cert)
curl -s http://<PI_IP>:8100/health ; echo " exit=$?"                             # refused (plain HTTP)
# the gateway reports its merchant link
curl -s --cacert certs/ca.pem https://127.0.0.1:8000/health | python -c "import json,sys; print(json.load(sys.stdin)['merchantLink'])"
```

Rotating: delete `certs/ca.key` deliberately (the script refuses to overwrite a CA), rerun F4.1–F4.4.
