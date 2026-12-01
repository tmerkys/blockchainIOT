"""Gateway -> merchant service (v3 F3-I): ask the merchant to countersign a voucher.

One keep-alive session (the request is on every voucher's path). A merchant
refusal comes back as `PolicyRejected` with the merchant's code (e.g.
`meter_mismatch`), so the device sees 422 + code and no transaction is sent. An
unreachable or misconfigured merchant is the gateway's problem: `RelayerNotReady`.
"""

from __future__ import annotations

import time
from typing import Any

import requests
from hexbytes import HexBytes

from gateway.policy import PolicyRejected


class MerchantUnavailable(Exception):
    pass


class MerchantClient:
    def __init__(self, url: str, timeout: float = 10.0, session: Any = None) -> None:
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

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
            raise MerchantUnavailable(f"merchant unreachable: {type(exc).__name__}") from exc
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
