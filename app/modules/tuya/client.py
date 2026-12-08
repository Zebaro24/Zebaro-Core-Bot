"""Smart Life through Tuya's device-sharing API: the one Home Assistant's Tuya integration signs in with.

No cloud project and no keys: the owner signs in once with the Smart Life app.

    1. Smart Life → Me → Settings → Account and Security → User Code.
    2. The code sent to the bot (/tuya → 🔑 Вход): `qr()` gives the QR, Smart Life scans it.
    3. `wait()` gets the session: its data center, the terminal and the token pair.

The session is kept in kv `tuya`. Every call goes through the SDK's `CustomerApi`, which encrypts the
query and body (AES-GCM), signs the headers and renews the token a minute before it ends. A renewed
token is written back to kv, so a restart keeps the sign-in. A refresh token Tuya no longer takes
fails the calls (502 on the watch) until the owner signs in again.

The SDK is synchronous (requests): its calls run in a thread, one at a time, so two renewals never
race. Its client id and schema are the ones Tuya issued for Home Assistant.
"""

import asyncio
import logging
import time
from typing import Any

import requests
from tuya_sharing.customerapi import CustomerApi, CustomerTokenInfo, SharingTokenListener
from tuya_sharing.exceptions import ApiRequestException
from tuya_sharing.user import LoginControl

from app.core import sql

logger = logging.getLogger("tuya.client")

CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
SCHEMA = "haauthorize"
KV_KEY = "tuya"
# What Smart Life's scanner opens: its own sign-in link around the token qr() got.
QR_PREFIX = "tuyaSmart--qrLogin?token="
WAIT_S = 120
POLL_S = 3


class TuyaError(Exception):
    """Tuya answered `success: false` (its code and message), or could not be reached (code 0)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{code} {message}")
        self.code = code


def _code(raw: Any) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


class _Renewed(SharingTokenListener):
    """The SDK renews the token in its thread; the new pair is saved after the call, in the loop."""

    def __init__(self) -> None:
        self.token: dict[str, Any] | None = None

    def update_token(self, token_info: dict[str, Any]) -> None:
        self.token = token_info


class TuyaClient:
    def __init__(self, session: dict[str, Any]) -> None:
        self.session = session
        self._renewed = _Renewed()
        self._api = CustomerApi(
            CustomerTokenInfo(session["token_info"]),
            CLIENT_ID,
            session["user_code"],
            session["endpoint"],
            self._renewed,
        )
        self._lock = asyncio.Lock()

    def _send(self, method: str, path: str, query: dict[str, Any] | None, body: dict[str, Any] | None) -> Any:
        if method == "GET":
            return self._api.get(path, query)
        return self._api.post(path, query, body)

    async def call(
        self, method: str, path: str, query: dict[str, Any] | None = None, body: dict[str, Any] | None = None
    ) -> Any:
        async with self._lock:
            try:
                response = await asyncio.to_thread(self._send, method, path, query, body)
            except ApiRequestException as e:
                raise TuyaError(_code(e.error_code), str(e.error_message)) from None
            except (requests.RequestException, ValueError) as e:
                raise TuyaError(0, f"unreachable: {e}") from e
            finally:
                if self._renewed.token is not None:
                    token, self._renewed.token = self._renewed.token, None
                    self.session = {**self.session, "token_info": token}
                    await _save({"token_info": token})
        if not isinstance(response, dict):
            # The SDK answers None for an HTTP error (and logs it).
            raise TuyaError(0, "no answer")
        return response.get("result")


async def _save(fields: dict[str, Any]) -> None:
    try:
        await sql.kv_merge(KV_KEY, fields)
    except Exception as e:
        logger.warning("Could not keep the Tuya session: %s", e)


async def session() -> dict[str, Any] | None:
    """The signed-in session, None when the owner has not signed in (or signed out)."""
    stored = await sql.kv_get(KV_KEY)
    if not stored or not stored.get("token_info") or not stored.get("endpoint"):
        return None
    return stored


async def qr(user_code: str) -> str:
    """The text of the QR the owner scans in Smart Life, for this User Code."""
    try:
        answer = await asyncio.to_thread(LoginControl().qr_code, CLIENT_ID, SCHEMA, user_code)
    except (requests.RequestException, ValueError) as e:
        raise TuyaError(0, f"unreachable: {e}") from e
    if not answer.get("success"):
        raise TuyaError(_code(answer.get("code")), str(answer.get("msg") or "refused"))
    return QR_PREFIX + str(answer["result"]["qrcode"])


async def wait(
    user_code: str, qr_text: str, timeout_s: float = WAIT_S, poll_s: float = POLL_S
) -> dict[str, Any] | None:
    """Ask until Smart Life has scanned the QR; the session, kept — or None when the time ran out."""
    token = qr_text.removeprefix(QR_PREFIX)
    until = time.monotonic() + timeout_s
    while time.monotonic() < until:
        await asyncio.sleep(poll_s)
        try:
            done, info = await asyncio.to_thread(LoginControl().login_result, token, CLIENT_ID, user_code)
        except (requests.RequestException, ValueError) as e:
            logger.warning("Tuya sign-in: no answer yet (%s)", e)
            continue
        if not done:
            continue
        made = {
            "user_code": user_code,
            "endpoint": info["endpoint"],
            "terminal_id": info.get("terminal_id", ""),
            "username": info.get("username", ""),
            "token_info": {
                "t": info["t"],
                "uid": info.get("uid", ""),
                "expire_time": info["expire_time"],
                "access_token": info["access_token"],
                "refresh_token": info["refresh_token"],
            },
        }
        await sql.kv_merge(KV_KEY, made)
        return made
    return None


async def sign_out() -> None:
    await sql.kv_merge(KV_KEY, {"token_info": None})
