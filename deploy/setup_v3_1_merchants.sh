#!/bin/sh
# v3.1 G4 prep, ON THE PI, run once:   cd ~/iotpay && sudo sh deploy/setup_v3_1_merchants.sh
#
# Adds four merchant-role services next to the v3 one (iotpay-merchant, ev_charging_scaled, :8100):
#   iotpay-merchant@toll    toll_scaled     :8110   toll operator
#   iotpay-merchant@sensor  sensor_data_scaled    :8120   the sensor (seller-first)        (G4 decision D1)
#   iotpay-merchant@agent   agent_compute_scaled  :8130   edge server                      (G4 decision D1)
#   iotpay-merchant@sensorfault sensor_data_scaled :8121  DISHONEST sensor for P3 only (decision D2): its own
#                          throwaway key, MERCHANT_SENSOR_FAULT=1 in ITS env file only (the honest instances
#                          never get it; the service refuses the flag on a buyer-first profile)
# Each has its OWN key, generated here as the `merchant` user straight into its env file
# (merchant/keygen.py; only the address is printed), and the v3 settings: same contract,
# chain, payout, allowlist and TLS material (/etc/iotpay-merchant/tls; the certificate names the
# Pi's IP, not a port). Existing env files and keys are never overwritten.
# Also updates the merchant code in /opt/iotpay-merchant/app and restarts the v3 service
# (its in-memory channel state is reset: docs/decisions.md).
set -eu

REPO=$(pwd)
APP=/opt/iotpay-merchant/app
VENV=/opt/iotpay-merchant/venv
ETC=/etc/iotpay-merchant
BASE=$ETC/merchant.env

[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
[ -f "$REPO/merchant/keygen.py" ] || { echo "run from the repo root (~/iotpay)"; exit 1; }
[ -f "$BASE" ] || { echo "no $BASE: deploy the v3 merchant first (docs/merchant-deploy.md)"; exit 1; }

echo "== 1. merchant code -> $APP"
rm -rf "$APP/merchant" "$APP/shared" "$APP/config"
cp -r "$REPO/merchant" "$REPO/shared" "$REPO/config" "$APP/"
chown -R root:merchant "$APP"
chmod -R u=rwX,g=rX,o= "$APP"

echo "== 2. env files and keys"
for spec in toll:toll_scaled:8110 sensor:sensor_data_scaled:8120 agent:agent_compute_scaled:8130 sensorfault:sensor_data_scaled:8121; do
  name=${spec%%:*}; rest=${spec#*:}; profile=${rest%%:*}; port=${rest#*:}
  env=$ETC/$name.env
  if [ -e "$env" ]; then
    echo "  $name: $env exists, kept as it is"
  else
    install -o merchant -g merchant -m 600 /dev/null "$env"
    # the v3 settings WITHOUT its key and without the v3-only lines (redirect keeps owner and mode)
    grep -vE '^(MERCHANT_PRIVATE_KEY|MERCHANT_SERVICE_PROFILE|MERCHANT_PORT|MERCHANT_PLAIN_PORT|MERCHANT_GAIN_SEED|MERCHANT_SENSOR_FAULT|MERCHANT_RATE_SWITCH)=' \
      "$BASE" > "$env"
    printf 'MERCHANT_SERVICE_PROFILE=%s\nMERCHANT_PORT=%s\n' "$profile" "$port" >> "$env"
    addr=$(cd "$APP" && sudo -u merchant "$VENV/bin/python" -m merchant.keygen "$env")
    echo "  $name: profile $profile, port $port, merchant address $addr"
  fi
  # D2: the fault flag, in the sensorfault env file only. Done here (not only on creation) so a
  # re-run adds it to an existing file; `>>` keeps the owner, the mode and the key line.
  if [ "$name" = sensorfault ] && ! grep -qx 'MERCHANT_SENSOR_FAULT=1' "$env"; then
    [ -z "$(tail -c 1 "$env")" ] || printf '\n' >> "$env"  # never glue the flag onto the key line
    printf 'MERCHANT_SENSOR_FAULT=1\n' >> "$env"
    echo "  sensorfault: fault flag added"
  fi
  # checks without printing anything secret: one key line, mode 600, owner merchant
  [ "$(grep -cE '^MERCHANT_PRIVATE_KEY=0x[0-9a-fA-F]{64}$' "$env")" = 1 ] || { echo "  $name: key line check FAILED"; exit 1; }
  [ "$(stat -c '%a %U' "$env")" = "600 merchant" ] || { echo "  $name: mode/owner check FAILED"; exit 1; }
  # D2: the fault flag exists only in the sensorfault env file
  if [ "$name" = sensorfault ]; then grep -qx 'MERCHANT_SENSOR_FAULT=1' "$env" || { echo "  sensorfault: flag missing"; exit 1; }
  else ! grep -q '^MERCHANT_SENSOR_FAULT=' "$env" || { echo "  $name: has a fault flag: FAILED"; exit 1; }; fi
  # P3 "attestor agrees": the rate switch runs only on PC-local instances, never on the Pi
  ! grep -q '^MERCHANT_RATE_SWITCH=' "$env" || { echo "  $name: has a rate switch: FAILED"; exit 1; }
done

echo "== 3. systemd"
cp "$REPO/deploy/merchant@.service" /etc/systemd/system/iotpay-merchant@.service
systemctl daemon-reload
systemctl restart iotpay-merchant
for name in toll sensor agent sensorfault; do
  systemctl enable --now "iotpay-merchant@$name"
  systemctl restart "iotpay-merchant@$name"  # picks up the code copied in step 1
done
sleep 4
for unit in iotpay-merchant iotpay-merchant@toll iotpay-merchant@sensor iotpay-merchant@agent iotpay-merchant@sensorfault; do
  echo "  $unit: $(systemctl is-active "$unit")"
done
echo "== 4. listening ports (expect 8100 8110 8120 8121 8130)"
ss -ltn | grep -E ':81(00|10|20|21|30) ' || true
echo "== done. Addresses again (no keys):"
for name in toll sensor agent sensorfault; do
  echo "  $name: $(cd "$APP" && sudo -u merchant "$VENV/bin/python" -m merchant.keygen --address "$ETC/$name.env")"
done
