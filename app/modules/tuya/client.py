"""The Tuya Cloud OpenAPI, signed (the "new signature", developer.tuya.com › iot › new-singnature).

A cloud project on iot.tuya.com linked to the owner's Smart Life account: its Access ID and Secret
(TUYA_CLIENT_ID / TUYA_SECRET) and its data center (TUYA_BASE_URL, Central Europe by default).
Every request is signed:

    stringToSign = METHOD \\n sha256(body) \\n <signed headers> \\n path?sorted-query
    sign = HMAC-SHA256(client_id [+ access_token] + t + nonce + stringToSign, secret), upper hex

The token (GET /v1.0/token?grant_type=1, about two hours) is cached and taken again a minute before
it ends, or when Tuya says it is no longer valid. The Trial plan counts calls per month (~26 000):
callers cache what they read (lights.py).
"""

import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

logger = logging.getLogger("tuya.client")

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
# Tuya's codes for a token that is gone: take a new one and try once more.
TOKEN_INVALID = {1010, 1011}


class TuyaError(Exception):
    """Tuya answered `success: false` (its code and message), or could not be reached (code 0)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{code} {message}")
        self.code = code


def string_to_sign(method: str, path: str, query: dict[str, Any] | None, body: bytes, headers: str = "") -> str:
    url = path + ("?" + urlencode(sorted(query.items())) if query else "")
    digest = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
    return f"{method}\n{digest}\n{headers}\n{url}"


def sign(secret: str, client_id: str, t: str, nonce: str, to_sign: str, access_token: str = "") -> str:
    message = client_id + access_token + t + nonce + to_sign
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest().upper()


class TuyaClient:
    def __init__(self, base_url: str, client_id: str, secret: str, http: httpx.AsyncClient | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.secret = secret
        self._http = http
        self._token = ""
        self._token_until = 0.0

    async def _send(self, method: str, path: str, query: dict[str, Any] | None, body: Any, token: str) -> Any:
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        t = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        headers = {
            "client_id": self.client_id,
            "t": t,
            "nonce": nonce,
            "sign_method": "HMAC-SHA256",
            "sign": sign(self.secret, self.client_id, t, nonce, string_to_sign(method, path, query, raw), token),
            "lang": "en",
        }
        if token:
            headers["access_token"] = token
        if raw:
            headers["Content-Type"] = "application/json"
        http = self._http or httpx.AsyncClient(timeout=10)
        try:
            # The query in the order it was signed in: sorted by key.
            params = sorted(query.items()) if query else None
            response = await http.request(method, self.base_url + path, params=params, content=raw, headers=headers)
        except httpx.HTTPError as e:
            raise TuyaError(0, f"unreachable: {e}") from e
        finally:
            if self._http is None:
                await http.aclose()
        try:
            data = response.json()
        except ValueError:
            raise TuyaError(0, f"not JSON (HTTP {response.status_code})") from None
        if not isinstance(data, dict) or not data.get("success"):
            if not isinstance(data, dict):
                raise TuyaError(0, "not an object")
            raise TuyaError(int(data.get("code") or 0), str(data.get("msg") or "failed"))
        return data.get("result")

    async def _access_token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        result = await self._send("GET", "/v1.0/token", {"grant_type": 1}, None, "")
        self._token = str(result["access_token"])
        # A minute early: a token that ends mid-request is a failed request.
        self._token_until = time.time() + int(result.get("expire_time") or 7200) - 60
        return self._token

    async def call(self, method: str, path: str, query: dict[str, Any] | None = None, body: Any = None) -> Any:
        try:
            return await self._send(method, path, query, body, await self._access_token())
        except TuyaError as e:
            if e.code not in TOKEN_INVALID:
                raise
            self._token = ""
            return await self._send(method, path, query, body, await self._access_token())
