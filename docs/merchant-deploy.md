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
# .env: point the gateway at the merchant service
#   MERCHANT_URL=http://192.168.32.65:8100
#   MERCHANT_ADDRESS=0xc154F645c9f7308C5D5533Da97c97e615BA99C04   (unchanged)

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
