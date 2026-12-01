"""TLS for every link (v3 F4): own CA, TLS 1.3 only, pinned CA, keep-alive, no HTTP fallback.

Links:  Pi -> gateway  (TLS; mTLS optional, `--mtls` / GATEWAY_MTLS=1)
        gateway -> merchant  (mTLS: the merchant requires the gateway's client cert)

Rules, as specified:
* servers speak TLS 1.3 only (`serve_tls`); clients refuse anything older;
* clients trust ONLY the project CA (`client_session`: verify = that file, no system
  store, no REQUESTS_CA_BUNDLE from the environment);
* there is no silent fallback: an `http://` URL is refused unless the caller passed
  an explicit legacy flag (`require_scheme`), and a failed handshake is an error;
* connections are kept alive, and opened BEFORE a session's first voucher (F3
  finding: a one-off delay on a session's first merchant request looks like an
  over-report), so the handshake cost is paid once per connection, measured
  separately (`measure_handshake`) and recorded as `tls_handshake_ms`.
"""

from __future__ import annotations

import socket
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

KEEP_ALIVE_S = 75  # > any gap between vouchers (2-4 s M5, 12-24 s L1) and uvicorn's 5 s default


class PlaintextRefused(SystemExit):
    pass


def require_scheme(url: str, *, allow_plain: bool, what: str) -> str:
    """'tls' for https URLs; 'off' for http only with the explicit legacy flag."""
    scheme = urlparse(url).scheme
    if scheme == "https":
        return "tls"
    if scheme == "http":
        if allow_plain:
            return "off"
        raise PlaintextRefused(
            f"{what}: {url} is plain HTTP. v3 F4 uses TLS on every link; set the explicit legacy "
            "flag to allow plain HTTP (documented per component), or use https://"
        )
    raise PlaintextRefused(f"{what}: unsupported URL scheme {scheme!r}")


def client_context(ca: str | Path, cert: str | Path | None = None, key: str | Path | None = None) -> ssl.SSLContext:
    """TLS 1.3-only client context that trusts only `ca` (and presents a client cert if given)."""
    if not Path(ca).is_file():
        raise SystemExit(f"TLS CA file not found: {ca}")
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(ca))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if cert:
        ctx.load_cert_chain(str(cert), str(key) if key else None)
    return ctx


def client_session(ca: str | Path, cert: str | Path | None = None, key: str | Path | None = None):
    """A keep-alive requests.Session pinned to the project CA, TLS 1.3 only."""
    import requests
    from requests.adapters import HTTPAdapter

    ctx = client_context(ca, cert, key)

    class _Adapter(HTTPAdapter):
        def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
            kwargs["ssl_context"] = ctx
            super().init_poolmanager(*args, **kwargs)

        def proxy_manager_for(self, *args: Any, **kwargs: Any):
            kwargs["ssl_context"] = ctx
            return super().proxy_manager_for(*args, **kwargs)

    s = requests.Session()
    s.trust_env = False  # no REQUESTS_CA_BUNDLE / proxies from the environment
    s.verify = str(ca)  # only the project CA, never the system store
    if cert:
        s.cert = (str(cert), str(key)) if key else str(cert)
    s.mount("https://", _Adapter())
    return s


@dataclass(frozen=True)
class Handshake:
    tcp_ms: float
    tls_ms: float
    version: str


def measure_handshake(url: str, ctx: ssl.SSLContext, timeout: float = 10.0) -> Handshake:
    """TCP connect and TLS handshake times to `url`'s host, on a probe connection.

    Separate from the keep-alive data connection, so the voucher path never pays
    for it; it is what one handshake costs on this link (`tls_handshake_ms`).
    """
    u = urlparse(url)
    port = u.port or 443
    t0 = time.perf_counter()
    raw = socket.create_connection((u.hostname, port), timeout=timeout)
    t1 = time.perf_counter()
    try:
        tls = ctx.wrap_socket(raw, server_hostname=u.hostname)
        t2 = time.perf_counter()
        version = tls.version() or "?"
        tls.close()
    except Exception:
        raw.close()
        raise
    return Handshake(round((t1 - t0) * 1000, 3), round((t2 - t1) * 1000, 3), version)


def serve_tls(app: Any, host: str, port: int, *, cert: str | Path, key: str | Path,
              ca: str | Path | None = None, require_client_cert: bool = False, log_level: str = "info") -> None:
    """Run `app` (object or import string) with uvicorn, TLS 1.3 only, long keep-alive.

    With `require_client_cert`, clients must present a cert issued by `ca` (mTLS).
    """
    tls_server(app, host, port, cert=cert, key=key, ca=ca, require_client_cert=require_client_cert,
               log_level=log_level).run()


def tls_server(app: Any, host: str, port: int, *, cert: str | Path, key: str | Path,
               ca: str | Path | None = None, require_client_cert: bool = False, log_level: str = "info"):
    """The uvicorn.Server `serve_tls` runs (separate so tests can start and stop one)."""
    import uvicorn

    for name, path in (("cert", cert), ("key", key)):
        if not Path(path).is_file():
            raise SystemExit(f"TLS {name} file not found: {path}")
    if require_client_cert and not (ca and Path(ca).is_file()):
        raise SystemExit("mTLS needs the CA file that issued the client certificates")
    config = uvicorn.Config(
        app, host=host, port=port, log_level=log_level, timeout_keep_alive=KEEP_ALIVE_S,
        ssl_certfile=str(cert), ssl_keyfile=str(key),
        ssl_ca_certs=str(ca) if ca else None,
        ssl_cert_reqs=ssl.CERT_REQUIRED if require_client_cert else ssl.CERT_NONE,
    )
    config.load()
    config.ssl.minimum_version = ssl.TLSVersion.TLSv1_3  # uvicorn has no flag for this
    return uvicorn.Server(config)


def serve_plain(app: Any, host: str, port: int, log_level: str = "info") -> None:
    """Legacy plain HTTP; callers reach this only behind an explicit flag."""
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level=log_level, timeout_keep_alive=KEEP_ALIVE_S)


def get_json(url: str, *, ca: str | Path | None = None, timeout: float = 10.0) -> Any:
    """Laptop-side probe of our own services (runner / load-harness preflight).

    https: pinned to the project CA (default <repo>/certs/ca.pem), TLS 1.3. http: only
    reaches a service that was itself started with its explicit plain-HTTP flag.
    """
    if urlparse(url).scheme == "https":
        ca = ca or Path(__file__).resolve().parent.parent / "certs" / "ca.pem"
        r = client_session(ca).get(url, timeout=timeout)
        r.raise_for_status()
        return r.json()
    import json
    import urllib.request

    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.load(resp)
