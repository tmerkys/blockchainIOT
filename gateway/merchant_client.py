"""Gateway -> merchant service (v3 F3-I, F4): ask the merchant to countersign a voucher.

One keep-alive session (the request is on every voucher's path). F4: https with
mTLS — the session trusts only the project CA and presents the gateway's client
certificate; plain http only with the explicit legacy flag. `warm()` opens the
connection (and measures one handshake) at gateway startup, so no voucher, and in
particular no session's FIRST voucher, pays a handshake (F3 smoke-test finding).

A merchant refusal comes back as `PolicyRejected` with the merchant's code (e.g.
`meter_mismatch`), so the device sees 422 + code and no transaction is sent. An
unreachable or misconfigured merchant is the gateway's problem: `RelayerNotReady`.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from hexbytes import HexBytes

from gateway.policy import PolicyRejected

log = logging.getLogger(__name__)


class MerchantUnavailable(Exception):
    pass


class MerchantClient:
    def __init__(self, url: str, timeout: float = 10.0, session: Any = None, *, tls: str = "off",
                 tls_context: Any = None) -> None:
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.tls = tls  # "off" | "tls" | "mtls"
        self._tls_context = tls_context
        self.handshake: dict[str, Any] | None = None

    @classmethod
    def from_config(cls, url: str, *, ca: str | None, cert: str | None, key: str | None,
                    allow_plain: bool) -> "MerchantClient":
        from shared.tls import client_context, client_session, require_scheme

        mode = require_scheme(url, allow_plain=allow_plain, what="MERCHANT_URL")
        if mode == "off":
            log.warning("gateway -> merchant over PLAIN HTTP (legacy flag set)")
            return cls(url, tls="off")
        if not ca:
            raise SystemExit("MERCHANT_URL is https but MERCHANT_TLS_CA is not set")
        mode = "mtls" if cert else "tls"
        return cls(url, session=client_session(ca, cert, key), tls=mode,
                   tls_context=client_context(ca, cert, key))

    def warm(self) -> dict[str, Any]:
        """Measure one handshake on a probe connection, then open the keep-alive data
        connection with GET /health. Called at gateway startup."""
        if self._tls_context is not None:
            from shared.tls import measure_handshake

            h = measure_handshake(self.url, self._tls_context, timeout=self.timeout)
            self.handshake = {"tcpMs": h.tcp_ms, "tlsMs": h.tls_ms, "version": h.version}
        r = self.session.get(f"{self.url}/health", timeout=self.timeout)
        r.raise_for_status()
        return {"tls": self.tls, **(self.handshake or {})}

    def offer(self, body: dict[str, Any]) -> tuple[dict[str, Any], float]:
        """v3.1 G2 (seller-first): ask the sensor for its next signed offer. A refusal
        (`unpaid_offer`, ...) comes back as PolicyRejected with the sensor's code."""
        started = time.perf_counter()
        try:
            r = self.session.post(f"{self.url}/offer", json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            log.error("sensor offer request failed (%s): %s", self.tls, type(exc).__name__)
            raise MerchantUnavailable(f"sensor unreachable ({self.tls}): {type(exc).__name__}") from exc
        ms = (time.perf_counter() - started) * 1000
        try:
            payload = r.json()
        except ValueError:
            payload = {}
        if r.status_code == 422 and payload.get("code"):
            raise PolicyRejected(payload["code"], f"sensor: {payload.get('reason', '')}")
        if r.status_code != 200:
            raise MerchantUnavailable(f"sensor answered HTTP {r.status_code}: {payload.get('code') or r.text[:120]}")
        return payload, ms

    def countersign(self, voucher: Any, service: dict[str, Any] | None, profile: str | None,
                    t0: float | None) -> tuple[HexBytes, dict[str, Any], float]:
        body = {
            "voucher": {
                "channel": voucher.channel, "nonce": voucher.nonce,
                "cumulativeAmount": int(voucher.cumulativeAmount),
                "serviceRef": HexBytes(voucher.serviceRef).to_0x_hex(), "deadline": voucher.deadline,
            },
            "profile": profile, "service": service or {}, "t0": t0 if t0 is not None else 0.0,
        }
        started = time.perf_counter()
        try:
            r = self.session.post(f"{self.url}/countersign", json=body, timeout=self.timeout)
        except requests.RequestException as exc:
            # No fallback to plain HTTP: a TLS failure is an error, logged, and no payment happens.
            log.error("merchant request failed (%s): %s", self.tls, type(exc).__name__)
            raise MerchantUnavailable(f"merchant unreachable ({self.tls}): {type(exc).__name__}") from exc
        ms = (time.perf_counter() - started) * 1000
        try:
            payload = r.json()
        except ValueError:
            payload = {}
        if r.status_code == 422 and payload.get("code"):
            raise PolicyRejected(payload["code"], f"merchant: {payload.get('reason', '')}")
        if r.status_code != 200:
            raise MerchantUnavailable(f"merchant answered HTTP {r.status_code}: {payload.get('code') or r.text[:120]}")
        return HexBytes(payload["sigMerchant"]), payload, ms
