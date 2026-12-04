import hashlib
import hmac
import json
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.modules.tuya import lights as tuya
from app.modules.tuya.client import EMPTY_SHA256, TuyaClient, TuyaError, sign, string_to_sign


def _status(**codes: Any) -> list[dict[str, Any]]:
    return [{"code": code, "value": value} for code, value in codes.items()]


def _spec(**ranges: dict[str, Any]) -> dict[str, Any]:
    return {
        "functions": [{"code": c, "type": "Integer", "values": json.dumps(v)} for c, v in ranges.items()],
        "status": [],
    }


BULB = {"id": "b1", "name": "Лампа кухня", "category": "dj", "online": True,
        "status": _status(switch_led=True, work_mode="white", bright_value_v2=505,
                          colour_data_v2=json.dumps({"h": 0, "s": 0, "v": 1000}))}  # fmt: skip
OLD_BULB = {"id": "b2", "name": "Лампа зал", "category": "dj", "online": True,
            "status": _status(switch_led=False, bright_value=140)}  # fmt: skip
STRIP = {"id": "s1", "name": "Лента", "category": "dd", "online": True,
         "status": _status(switch_led=True, work_mode="colour",
                           colour_data_v2=json.dumps({"h": 240, "s": 1000, "v": 500}))}  # fmt: skip
SENSOR = {"id": "t1", "name": "Датчик", "category": "wsdcg", "online": True,
          "status": _status(va_temperature=224, va_humidity=48, battery_percentage=80)}  # fmt: skip
PLUG = {"id": "p1", "name": "Розетка", "category": "cz", "online": True, "status": _status(switch_1=True)}

SPECS = {
    "b1": _spec(bright_value_v2={"min": 10, "max": 1000}),
    "b2": _spec(bright_value={"min": 25, "max": 255}),
    "s1": _spec(),
    "t1": {
        "functions": [],
        "status": [
            {"code": "va_temperature", "values": '{"scale":1}'},
            {"code": "va_humidity", "values": '{"scale":0}'},
        ],
    },
}


class FakeCloud:
    """The Tuya client's `call`, answering from the devices above; records every command."""

    def __init__(self, devices: list[dict[str, Any]], page: int = 2) -> None:
        self.devices = devices
        self.page = page
        self.client_id = "id"
        self.commands: list[tuple[str, list[dict[str, Any]]]] = []
        self.calls: list[str] = []

    async def call(self, method: str, path: str, query: dict[str, Any] | None = None, body: Any = None) -> Any:
        self.calls.append(path)
        if path == "/v1.0/iot-01/associated-users/devices":
            start = int((query or {}).get("last_row_key") or 0)
            chunk = self.devices[start : start + self.page]
            more = start + self.page < len(self.devices)
            return {"devices": chunk, "has_more": more, "last_row_key": str(start + self.page) if more else ""}
        if path.endswith("/specifications"):
            device = path.split("/")[-2]
            if device not in SPECS:
                raise TuyaError(1106, "permission deny")
            return SPECS[device]
        if path.endswith("/commands"):
            self.commands.append((path.split("/")[-2], body["commands"]))
            return True
        raise AssertionError(path)


def _lights(devices=None) -> tuple[tuya.Lights, FakeCloud]:
    cloud = FakeCloud(devices if devices is not None else [BULB, OLD_BULB, STRIP, SENSOR, PLUG])
    return tuya.Lights(cloud), cloud  # type: ignore[arg-type]


# --- signing ----------------------------------------------------------------------------------------


def test_the_string_to_sign_sorts_the_query_and_hashes_the_body():
    assert (
        string_to_sign("GET", "/v1.0/token", {"grant_type": 1}, b"")
        == f"GET\n{EMPTY_SHA256}\n\n/v1.0/token?grant_type=1"
    )
    body = b'{"commands":[]}'
    signed = string_to_sign("POST", "/v1.0/x", {"b": 2, "a": 1}, body)
    assert signed == f"POST\n{hashlib.sha256(body).hexdigest()}\n\n/v1.0/x?a=1&b=2"


def test_a_business_call_signs_with_the_token_and_upper_hex():
    expected = hmac.new(b"secret", b"cidTOKEN123nonceS", hashlib.sha256).hexdigest().upper()
    assert sign("secret", "cid", "123", "nonce", "S", "TOKEN") == expected


@pytest.mark.asyncio
async def test_the_token_is_kept_and_taken_again_when_tuya_drops_it(mocker):
    client = TuyaClient("https://openapi.tuyaeu.com", "cid", "secret")
    tokens = iter(["t1", "t2"])
    sent: list[tuple[str, str]] = []
    business = iter([TuyaError(1010, "token invalid"), {"ok": 1}, {"ok": 2}])

    async def send(method, path, query, body, token):
        if path == "/v1.0/token":
            return {"access_token": next(tokens), "expire_time": 7200}
        sent.append((path, token))
        answer = next(business)
        if isinstance(answer, Exception):
            raise answer
        return answer

    mocker.patch.object(client, "_send", side_effect=send)
    assert await client.call("GET", "/v1.0/a") == {"ok": 1}
    assert await client.call("GET", "/v1.0/b") == {"ok": 2}
    assert sent == [("/v1.0/a", "t1"), ("/v1.0/a", "t2"), ("/v1.0/b", "t2")]


# --- reading ----------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_lists_sensors_then_all_then_the_lights_by_name():
    lights, cloud = _lights()

    got = await lights.read()

    assert got["sensors"] == [
        {"id": "t1", "name": "Датчик", "online": True, "temp": 22.4, "humidity": 48.0, "battery": 80}
    ]
    assert [(x["id"], x["kind"], x["on"], x["bright"]) for x in got["lights"]] == [
        ("all", "all", True, None),
        ("b2", "bulb", False, 50),  # 140 of 25–255
        ("b1", "bulb", True, 50),  # 505 of 10–1000
        ("s1", "strip", True, 50),  # colour mode: its v 500 of 1000
    ]
    strip = got["lights"][3]
    assert strip["colour"] == {"h": 240, "s": 100} and strip["can_colour"]
    assert got["lights"][2]["colour"] is None  # white mode
    # Every page of the account, then each device's specification once.
    assert cloud.calls.count("/v1.0/iot-01/associated-users/devices") == 3

    await lights.read()
    assert cloud.calls.count("/v1.0/iot-01/associated-users/devices") == 3  # kept CACHE_S seconds
    assert sum(c.endswith("/specifications") for c in cloud.calls) == 4


@pytest.mark.asyncio
async def test_one_light_has_no_all():
    lights, _ = _lights([BULB])
    assert [x["id"] for x in (await lights.read())["lights"]] == ["b1"]


# --- switching --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_brightness_goes_out_in_each_bulbs_own_range():
    lights, cloud = _lights()

    await lights.set("b1", on=True, bright=100)
    await lights.set("b2", bright=50)

    assert cloud.commands == [
        ("b1", [{"code": "switch_led", "value": True}, {"code": "bright_value_v2", "value": 1000}]),
        ("b2", [{"code": "bright_value", "value": 140}]),
    ]


@pytest.mark.asyncio
async def test_a_colour_switches_to_colour_mode_and_keeps_the_brightness():
    lights, cloud = _lights()

    await lights.set("s1", colour={"h": 120, "s": 50})
    await lights.set("s1", bright=20)
    await lights.set("b1", white=True)

    colour = {"code": "colour_data_v2", "value": {"h": 120, "s": 500, "v": 500}}
    assert cloud.commands[0] == ("s1", [{"code": "work_mode", "value": "colour"}, colour])
    # In colour mode the brightness is the colour's v.
    assert cloud.commands[1] == ("s1", [{"code": "colour_data_v2", "value": {"h": 240, "s": 1000, "v": 200}}])
    assert cloud.commands[2] == ("b1", [{"code": "work_mode", "value": "white"}])


@pytest.mark.asyncio
async def test_all_switches_every_light_and_nothing_else():
    lights, cloud = _lights()

    got = await lights.set("all", on=False)

    assert sorted(device for device, _ in cloud.commands) == ["b1", "b2", "s1"]
    assert all(commands == [{"code": "switch_led", "value": False}] for _, commands in cloud.commands)
    assert "lights" in got


@pytest.mark.asyncio
async def test_an_unknown_light_is_refused():
    lights, _ = _lights()
    with pytest.raises(tuya.UnknownLight):
        await lights.set("t1", on=True)  # a sensor is not a light


def test_no_keys_no_lights():
    assert tuya.lights("https://x", "", "") is None
    assert tuya.lights("https://x", "id", "secret") is not None
