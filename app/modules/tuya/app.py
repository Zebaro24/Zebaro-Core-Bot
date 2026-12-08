"""Smart Life's own mobile API: what the phone app talks to, for the data points the device-sharing API
(client.py) does not carry.

Home Assistant's sign-in sees only a device's standard codes. The bedside lamp's zones — its dome,
sides and the white down, each switched on its own, the dome's brightness and colours — are DPs of its
own (101–110), and that API refuses them (08.12.2026: every command shape answered 2008/1100). The app
API takes any DP by number, as the phone does; ioBroker.tuya (@tuyapi/cloud), aventproxy and
tuya-rtsp-bridge use it the same way.

Sign-in without a password (/tuya → 🔑 Вход → зоны): Smart Life mails a code to the address, the code
is traded for a session (`sid`), kept in kv `tuya_app` with the data center it belongs to. A session Tuya no
longer takes (errors below) is dropped: the zones go quiet until the owner signs in again, the rest of
the lights go on through client.py.

The keys are the Smart Life app's own, as the projects above publish them — not the owner's. Tuya may
change them with an app update; then the sign-in fails until they are replaced here.
"""

import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any

import httpx

from app.core import sql

logger = logging.getLogger("tuya.app")

KEY = "ekmnwp9f5pnh3trdtpgy"
SECRET = "r3me7ghmxjevrvnpemwmhw3fxtacphyg"  # noqa: S105 — the app's published key, not a password
SECRET2 = "jfg5rs5kkmrj5mxahugvucrsvw43t48x"
CERT = "0F:C3:61:99:9C:C0:C3:5B:A8:AC:A5:7D:AA:55:93:A2:0C:F5:57:27:70:2E:A8:5A:D7:B3:22:89:49:F8:88:FE"
KV_KEY = "tuya_app"
ENDPOINT = "https://a1.tuyaeu.com/api.json"
# The phone's country code the account was made with (Austria).
COUNTRY = "43"
TIMEOUT_S = 10
# A read for the watch waits no longer: the zones are left out rather than the lights late.
READ_TIMEOUT_S = 4
# Only these parameters are signed, in name order; postData by a shuffled MD5 of itself.
_SIGNED = {"a", "v", "lat", "lon", "lang", "deviceId", "appVersion", "ttid", "isH5", "h5Token", "os",
           "clientId", "postData", "time", "requestId", "et", "n4h5", "sid", "chKey", "sp"}  # fmt: skip
# What Tuya answers for a session it no longer takes (a bad signature or a device refused is not that).
_EXPIRED = {"USER_SESSION_INVALID", "USER_SESSION_LOSS"}


class AppError(Exception):
    """Tuya refused (its errorCode), or could not be reached ("unreachable")."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code} {message}")
        self.code = code


def sign(params: dict[str, str]) -> str:
    picked = {k: v for k, v in params.items() if k in _SIGNED and v}
    if picked.get("postData"):
        m = hashlib.md5(picked["postData"].encode()).hexdigest()  # noqa: S324 — Tuya's scheme, not a secret
        picked["postData"] = m[8:16] + m[0:8] + m[24:32] + m[16:24]
    text = "||".join(f"{k}={picked[k]}" for k in sorted(picked))
    return hmac.new(f"{CERT}_{SECRET2}_{SECRET}".encode(), text.encode(), hashlib.sha256).hexdigest()


async def _call(
    action: str, data: dict[str, Any] | None, sid: str = "", endpoint: str = ENDPOINT, timeout: float = TIMEOUT_S
) -> Any:
    params = {
        "a": action,
        "v": "1.0",
        "time": str(int(time.time())),
        "appVersion": "5.10.0",
        "clientId": KEY,
        "deviceId": "zebaro" + "0" * 38,
        "et": "0.0.1",
        "lang": "en",
        "os": "Android",
        "platform": "Android",
        "requestId": str(uuid.uuid4()),
        "sid": sid,
        "ttid": "smart_life",
    }
    if data is not None:
        params["postData"] = json.dumps(data, separators=(",", ":"))
    params["sign"] = sign(params)
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            answer = (await http.post(endpoint, data=params)).json()
    except (httpx.HTTPError, ValueError) as e:
        raise AppError("unreachable", str(e)) from e
    if not isinstance(answer, dict):
        raise AppError("bad_answer", type(answer).__name__)
    if not answer.get("success"):
        code = str(answer.get("errorCode") or "refused")
        if sid and code in _EXPIRED:
            await _drop(sid)
        raise AppError(code, str(answer.get("errorMsg") or ""))
    return answer.get("result")


async def _drop(sid: str) -> None:
    """Forget a session Tuya no longer takes — unless a new sign-in has replaced it meanwhile."""
    stored = await session()
    if stored is not None and stored.get("sid") == sid:
        await _save({"sid": None})


async def _save(fields: dict[str, Any]) -> None:
    try:
        await sql.kv_merge(KV_KEY, fields)
    except Exception as e:
        logger.warning("Could not keep the Smart Life app session: %s", e)


async def session() -> dict[str, Any] | None:
    try:
        stored = await sql.kv_get(KV_KEY)
    except Exception:
        logger.warning("No Smart Life app session: the kv is not readable", exc_info=True)
        return None
    return stored if stored and stored.get("sid") else None


async def last_email() -> str:
    """The address a code went to last, signed in or not ("" when none): the sign-in offers it again."""
    try:
        stored = await sql.kv_get(KV_KEY) or {}
    except Exception:
        return ""
    return str(stored.get("email") or "")


async def send_code(email: str, country: str = COUNTRY) -> None:
    """Smart Life mails a sign-in code to the account's address."""
    await _call("thing.m.user.email.code.send", {"email": email, "countryCode": country, "type": 1})
    # The session in use stays until the code replaces it: a mistyped address loses nothing.
    await _save({"email": email, "country": country})


async def sign_in(code: str) -> dict[str, Any]:
    """The mailed code for a session, kept; raises when no code was asked for or Tuya refuses it."""
    stored = await sql.kv_get(KV_KEY) or {}
    if not stored.get("email"):
        raise AppError("no_email", "ask for a code first")
    result = await _call(
        "thing.m.user.email.code.login",
        {"email": stored["email"], "code": code, "countryCode": stored.get("country") or COUNTRY},
    )
    if not isinstance(result, dict) or not result.get("sid"):
        raise AppError("no_sid", "Smart Life answered no session")
    api = (result.get("domain") or {}).get("mobileApiUrl")
    made = {"sid": result["sid"], "endpoint": f"{api.rstrip('/')}/api.json" if api else ENDPOINT}
    await sql.kv_merge(KV_KEY, made)
    return {**stored, **made}


async def sign_out() -> None:
    await _save({"sid": None})


async def dps(device_id: str) -> dict[str, Any] | None:
    """Every DP of the device as the cloud last heard it ({"101": true, …}); None when not signed in."""
    s = await session()
    if s is None:
        return None
    result = await _call(
        "tuya.m.device.get", {"devId": device_id}, s["sid"], s.get("endpoint") or ENDPOINT, READ_TIMEOUT_S
    )
    found = result.get("dps") if isinstance(result, dict) else None
    return found if isinstance(found, dict) else {}


async def publish(device_id: str, values: dict[str, Any]) -> None:
    """Set DPs by number; raises AppError when not signed in or refused."""
    s = await session()
    if s is None:
        raise AppError("signed_out", "/tuya → 🔑 Вход → зоны")
    await _call(
        "tuya.m.device.dp.publish",
        {"devId": device_id, "gwId": device_id, "dps": values},
        s["sid"],
        s.get("endpoint") or ENDPOINT,
    )
