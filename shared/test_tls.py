"""v3 F4: TLS on every link — real uvicorn TLS servers on 127.0.0.1, real clients.

Certificates are generated per test session with `cryptography` (a project CA, a
second unrelated CA, server and client certs), mirroring scripts/make_certs.sh.
"""

import datetime as dt
import ipaddress
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

import pytest
import requests

# Server-side test (it starts TLS servers): needs cryptography + fastapi, which the Pi's
# device-only venv does not have. Skip there instead of failing collection.
pytest.importorskip("cryptography")
pytest.importorskip("fastapi")

_ROOT = Path(__file__).resolve().parent.parent
for p in (str(_ROOT), str(_ROOT / "device"), str(_ROOT / "shared")):
    if p not in sys.path:
        sys.path.insert(0, p)

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from shared.tls import (  # noqa: E402
    PlaintextRefused,
    client_context,
    client_session,
    measure_handshake,
    require_scheme,
    tls_server,
)

# --- certificates ------------------------------------------------------------------------


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _write_key(path, key):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))


def _ca(dirpath, cn):
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(_name(cn)).issuer_name(_name(cn)).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .sign(key, hashes.SHA256()))
    (dirpath / f"{cn}.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    _write_key(dirpath / f"{cn}.key", key)
    return cert, key


def _leaf(dirpath, name, ca_cert, ca_key, *, server):
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(_name(name)).issuer_name(ca_cert.subject).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
         .not_valid_after(now + dt.timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if server
                                              else ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False))
    if server:
        b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                                                         x509.DNSName("localhost")]), critical=False)
    cert = b.sign(ca_key, hashes.SHA256())
    (dirpath / f"{name}.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    _write_key(dirpath / f"{name}.key", key)


@pytest.fixture(scope="session")
def certs(tmp_path_factory):
    d = tmp_path_factory.mktemp("certs")
    ca_cert, ca_key = _ca(d, "ca")
    other_cert, other_key = _ca(d, "other-ca")
    _leaf(d, "server", ca_cert, ca_key, server=True)
    _leaf(d, "client", ca_cert, ca_key, server=False)
    _leaf(d, "rogue-client", other_cert, other_key, server=False)
    _leaf(d, "rogue-server", other_cert, other_key, server=True)
    return d


# --- servers -----------------------------------------------------------------------------------


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _app():
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


class _Server:
    def __init__(self, certs, *, mtls=False, cert="server"):
        self.port = _free_port()
        self.server = tls_server(_app(), "127.0.0.1", self.port, cert=certs / f"{cert}.pem",
                                 key=certs / f"{cert}.key", ca=certs / "ca.pem", require_client_cert=mtls,
                                 log_level="warning")
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.02)
        self.url = f"https://127.0.0.1:{self.port}"

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=5)


@pytest.fixture
def server(certs):
    s = _Server(certs)
    yield s
    s.stop()


@pytest.fixture
def mtls_server(certs):
    s = _Server(certs, mtls=True)
    yield s
    s.stop()


# --- TLS 1.3, pinned CA ---------------------------------------------------------------------


def test_client_with_the_project_ca_connects_over_tls13(server, certs):
    s = client_session(certs / "ca.pem")
    assert s.get(f"{server.url}/health", timeout=5).json() == {"status": "ok"}
    h = measure_handshake(server.url, client_context(certs / "ca.pem"))
    assert h.version == "TLSv1.3" and h.tls_ms > 0 and h.tcp_ms >= 0


def test_client_pinned_to_another_ca_cannot_connect(server, certs):
    """Spec test: a client with the wrong certificate (trust anchor) cannot connect."""
    with pytest.raises(requests.exceptions.SSLError):
        client_session(certs / "other-ca.pem").get(f"{server.url}/health", timeout=5)


def test_server_with_a_cert_from_another_ca_is_refused_by_the_client(certs):
    rogue = _Server(certs, cert="rogue-server")
    try:
        with pytest.raises(requests.exceptions.SSLError):
            client_session(certs / "ca.pem").get(f"{rogue.url}/health", timeout=5)
    finally:
        rogue.stop()


def test_plain_http_to_the_tls_port_is_rejected(server):
    """Spec test: an HTTP request to the TLS port does not get an answer."""
    with pytest.raises(requests.exceptions.RequestException):
        r = requests.get(f"http://127.0.0.1:{server.port}/health", timeout=5)
        assert r.status_code != 200  # if anything came back at all, it is not the app
        raise requests.exceptions.RequestException(f"HTTP {r.status_code}")


def test_tls12_clients_are_refused(server, certs):
    ctx = ssl.create_default_context(cafile=str(certs / "ca.pem"))
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as raw:
        with pytest.raises(ssl.SSLError):
            ctx.wrap_socket(raw, server_hostname="127.0.0.1")


def test_the_session_keeps_one_connection_alive(server, certs):
    s = client_session(certs / "ca.pem")
    for _ in range(5):
        s.get(f"{server.url}/health", timeout=5)
    pools = s.get_adapter(server.url).poolmanager.pools
    opened = sum(pools[k].num_connections for k in list(pools.keys()))
    assert opened == 1  # five requests, one TCP+TLS connection


def test_the_session_ignores_the_environments_ca_bundle(server, certs, monkeypatch):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(certs / "other-ca.pem"))
    assert client_session(certs / "ca.pem").get(f"{server.url}/health", timeout=5).status_code == 200


# --- mTLS -------------------------------------------------------------------------------------


def test_mtls_server_refuses_a_client_without_a_certificate(mtls_server, certs):
    with pytest.raises(requests.exceptions.RequestException):
        client_session(certs / "ca.pem").get(f"{mtls_server.url}/health", timeout=5)


def test_mtls_server_refuses_a_client_cert_from_another_ca(mtls_server, certs):
    s = client_session(certs / "ca.pem", certs / "rogue-client.pem", certs / "rogue-client.key")
    with pytest.raises(requests.exceptions.RequestException):
        s.get(f"{mtls_server.url}/health", timeout=5)


def test_mtls_server_accepts_the_project_client_cert(mtls_server, certs):
    s = client_session(certs / "ca.pem", certs / "client.pem", certs / "client.key")
    assert s.get(f"{mtls_server.url}/health", timeout=5).status_code == 200


# --- no fallback to plain HTTP: legacy only with an explicit flag ------------------------------


def test_plain_http_urls_need_the_explicit_legacy_flag():
    with pytest.raises(PlaintextRefused):
        require_scheme("http://10.0.0.1:8000", allow_plain=False, what="X")
    assert require_scheme("http://10.0.0.1:8000", allow_plain=True, what="X") == "off"
    assert require_scheme("https://10.0.0.1:8000", allow_plain=False, what="X") == "tls"


def test_device_transport_refuses_plain_http_without_the_flag(server, certs):
    from transport.http_client import transport_from_env

    # the device imports the module flat (`tls`, as on the Pi), so match the base class
    with pytest.raises(SystemExit, match="plain HTTP"):
        transport_from_env({"GATEWAY_URL": "http://127.0.0.1:1"})
    assert transport_from_env({"GATEWAY_URL": "http://127.0.0.1:1", "ALLOW_PLAINTEXT_HTTP": "1"}).tls == "off"
    t = transport_from_env({"GATEWAY_URL": server.url, "DEVICE_TLS_CA": str(certs / "ca.pem")})
    assert t.tls == "tls" and t.tls_handshake["version"] == "TLSv1.3"
    assert t.health()["status"] == "ok"


def test_device_transport_with_a_wrong_ca_fails_instead_of_falling_back(server, certs):
    from transport.http_client import transport_from_env

    with pytest.raises(ssl.SSLError):
        transport_from_env({"GATEWAY_URL": server.url, "DEVICE_TLS_CA": str(certs / "other-ca.pem")})


def test_gateway_merchant_client_uses_mtls_and_refuses_plain_http(mtls_server, certs):
    from gateway.merchant_client import MerchantClient

    with pytest.raises(PlaintextRefused):
        MerchantClient.from_config("http://127.0.0.1:1", ca=None, cert=None, key=None, allow_plain=False)
    assert MerchantClient.from_config("http://127.0.0.1:1", ca=None, cert=None, key=None, allow_plain=True).tls == "off"
    mc = MerchantClient.from_config(mtls_server.url, ca=str(certs / "ca.pem"), cert=str(certs / "client.pem"),
                                    key=str(certs / "client.key"), allow_plain=False)
    link = mc.warm()
    assert link["tls"] == "mtls" and link["version"] == "TLSv1.3" and link["tlsMs"] > 0
