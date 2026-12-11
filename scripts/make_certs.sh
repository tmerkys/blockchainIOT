#!/usr/bin/env bash
# v3 F4: own CA + certificates for every TLS link. Run on the gateway PC:
#
#   scripts/make_certs.sh --gateway-ip 192.168.32.54 --merchant-ip 192.168.32.65 [--out certs]
#
# Produces (ECDSA P-256, SHA-256; IP SANs because the lab has no DNS):
#   ca.pem / ca.key                 the project CA. ca.key NEVER leaves this PC.
#   gateway.pem / gateway.key       gateway TLS server (Pi -> gateway)
#   merchant.pem / merchant.key     merchant TLS server (gateway -> merchant), for the Pi
#   gateway-client.pem / .key       gateway's client cert for mTLS to the merchant
#   device-client.pem / .key        the Pi's client cert, for the optional device mTLS
# Private keys are mode 600 and certs/ is gitignored: nothing here is ever committed.
set -euo pipefail

OUT=certs
GATEWAY_IP=""
MERCHANT_IP=""
DAYS=825
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --gateway-ip) GATEWAY_IP="$2"; shift 2 ;;
    --merchant-ip) MERCHANT_IP="$2"; shift 2 ;;
    --days) DAYS="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$GATEWAY_IP" ] && [ -n "$MERCHANT_IP" ] || { echo "need --gateway-ip and --merchant-ip" >&2; exit 2; }
command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 2; }

mkdir -p "$OUT"
cd "$OUT"
umask 077
# Git Bash on Windows rewrites "/CN=..." into a path; this stops it (no-op elsewhere).
export MSYS_NO_PATHCONV=1

if [ -e ca.key ]; then
  echo "ca.key exists in $OUT; refusing to overwrite the CA (delete it deliberately to rotate)" >&2
  exit 1
fi

key() { openssl ecparam -name prime256v1 -genkey -noout -out "$1" && chmod 600 "$1"; }

key ca.key
openssl req -x509 -new -key ca.key -sha256 -days "$DAYS" -subj "/CN=iotpay-v3-ca" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out ca.pem

issue() {  # name CN extfile-lines
  local name="$1" cn="$2" ext="$3"
  key "$name.key"
  openssl req -new -key "$name.key" -subj "/CN=$cn" -out "$name.csr"
  printf '%b\n' "$ext" > "$name.ext"
  openssl x509 -req -in "$name.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -sha256 \
    -days "$DAYS" -extfile "$name.ext" -out "$name.pem"
  rm -f "$name.csr" "$name.ext"
}

SERVER="basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth"
CLIENT="basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth"

issue gateway "iotpay-gateway" "$SERVER\nsubjectAltName=IP:$GATEWAY_IP,IP:127.0.0.1,DNS:localhost"
issue merchant "iotpay-merchant" "$SERVER\nsubjectAltName=IP:$MERCHANT_IP,IP:127.0.0.1,DNS:localhost"
issue gateway-client "iotpay-gateway-client" "$CLIENT"
issue device-client "iotpay-device-client" "$CLIENT"
rm -f ca.srl

for c in gateway merchant gateway-client device-client; do
  openssl verify -CAfile ca.pem "$c.pem" >/dev/null
done
echo "certificates in $OUT (keys mode 600, never commit):"
ls -l
