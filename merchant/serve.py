"""Run the merchant service (v3 F3 + F4): TLS 1.3, mTLS by default.

    MERCHANT_ENV_FILE=/etc/iotpay-merchant/merchant.env python -m merchant.serve

The gateway must present a client certificate issued by the project CA (mTLS),
on top of the IP allowlist from F3. TLS material, from the merchant env file:

    MERCHANT_TLS_CERT   default /etc/iotpay-merchant/tls/merchant.pem
    MERCHANT_TLS_KEY    default /etc/iotpay-merchant/tls/merchant.key   (mode 600, merchant)
    MERCHANT_TLS_CA     default /etc/iotpay-merchant/tls/ca.pem
    MERCHANT_MTLS       default 1; 0 = TLS without client certificates
    MERCHANT_PLAIN_HTTP 1 = legacy plain HTTP (explicit; no fallback otherwise)
    MERCHANT_HOST / MERCHANT_PORT   default 0.0.0.0 / 8100
    MERCHANT_PLAIN_PORT  E2 ablation only (variant V1): ALSO serve plain HTTP on this port,
                         from the same process and merchant state, still behind the IP
                         allowlist. Unset in every non-ablation deployment.
"""

from __future__ import annotations

import os
from pathlib import Path

from merchant.service import Merchant, MerchantConfig, _load_env_file, create_app
from shared.tls import serve_plain, serve_tls

TLS_DIR = Path("/etc/iotpay-merchant/tls")


def _flag(env: dict[str, str], name: str, default: bool) -> bool:
    raw = (env.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise SystemExit(f"{name} must be 0 or 1")


def main() -> None:
    path = os.environ.get("MERCHANT_ENV_FILE")
    env = {**(_load_env_file(Path(path)) if path else {}),
           **{k: v for k, v in os.environ.items() if k.startswith("MERCHANT_")}}
    app = create_app(Merchant(MerchantConfig.from_env(env)))
    host = env.get("MERCHANT_HOST", "0.0.0.0")
    port = int(env.get("MERCHANT_PORT", "8100"))
    if _flag(env, "MERCHANT_PLAIN_HTTP", False):
        print("WARNING: merchant service on PLAIN HTTP (MERCHANT_PLAIN_HTTP=1, legacy)")
        serve_plain(app, host, port)
        return
    plain_port = (env.get("MERCHANT_PLAIN_PORT") or "").strip()
    if plain_port:
        # E2 V1 needs a plain-HTTP merchant link while V2/V3 use mTLS, with no restarts in
        # between: a second listener in a thread (uvicorn installs signal handlers only in the
        # main thread, so SIGTERM still stops the TLS server and with it the process).
        import threading

        import uvicorn

        from shared.tls import KEEP_ALIVE_S

        plain = uvicorn.Server(uvicorn.Config(app, host=host, port=int(plain_port), log_level="info",
                                              timeout_keep_alive=KEEP_ALIVE_S))
        threading.Thread(target=plain.run, name="plain-http", daemon=True).start()
        print(f"WARNING: also serving PLAIN HTTP on :{plain_port} (E2 ablation, MERCHANT_PLAIN_PORT)")
    serve_tls(
        app, host, port,
        cert=env.get("MERCHANT_TLS_CERT") or TLS_DIR / "merchant.pem",
        key=env.get("MERCHANT_TLS_KEY") or TLS_DIR / "merchant.key",
        ca=env.get("MERCHANT_TLS_CA") or TLS_DIR / "ca.pem",
        require_client_cert=_flag(env, "MERCHANT_MTLS", True),
    )


if __name__ == "__main__":
    main()
