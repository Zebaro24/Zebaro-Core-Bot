import json
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
from tuya_sharing.exceptions import ApiRequestException

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

from app.modules.tuya import client as tuya_client
from app.modules.tuya import lights as tuya
from app.modules.tuya.client import QR_PREFIX, TuyaClient, TuyaError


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

    def __init__(self, devices: list[dict[str, Any]]) -> None:
        # Two homes: the devices split between them.
        self.homes = {"h1": devices[:2], "h2": devices[2:]}
        self.commands: list[tuple[str, list[dict[str, Any]]]] = []
        self.calls: list[str] = []

    async def call(self, method: str, path: str, query: dict[str, Any] | None = None, body: Any = None) -> Any:
        self.calls.append(path)
        if path == "/v1.0/m/life/users/homes":
            return [{"ownerId": home, "name": home} for home in self.homes]
        if path == "/v1.0/m/life/ha/home/devices":
            return self.homes[(query or {})["homeId"]]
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


# --- the client and the sign-in -------------------------------------------------------------------

SESSION: dict[str, Any] = {
    "user_code": "U1",
    "endpoint": "https://apigw.tuyaeu.com",
    "terminal_id": "T1",
    "username": "me",
    "token_info": {"t": 0, "uid": "u", "expire_time": 7200, "access_token": "a", "refresh_token": "r"},
}


@pytest.fixture
def kv(mocker):
    store: dict[str, Any] = {}

    async def merge(key, fields):
        store[key] = {**store.get(key, {}), **fields}

    async def get(key):
        return store.get(key)

    mocker.patch.object(tuya_client.sql, "kv_merge", side_effect=merge)
    mocker.patch.object(tuya_client.sql, "kv_get", side_effect=get)
    return store


@pytest.mark.asyncio
async def test_a_call_answers_the_result_and_keeps_a_renewed_token(kv):
    client = TuyaClient(SESSION)

    def get(path, query):
        client._renewed.update_token({**SESSION["token_info"], "access_token": "a2"})
        return {"success": True, "result": [1]}

    client._api = MagicMock(get=get)
    assert await client.call("GET", "/v1.0/m/life/users/homes") == [1]
    assert kv["tuya"]["token_info"]["access_token"] == "a2"
    assert client.session["token_info"]["access_token"] == "a2"


@pytest.mark.asyncio
async def test_tuya_refusing_or_unreachable_is_a_tuya_error(kv):
    client = TuyaClient(SESSION)
    client._api = MagicMock()
    client._api.get.side_effect = ApiRequestException(error_code="1010", error_message="token invalid")
    with pytest.raises(TuyaError) as refused:
        await client.call("GET", "/x")
    assert refused.value.code == 1010

    client._api.post.side_effect = requests.ConnectionError("down")
    with pytest.raises(TuyaError) as down:
        await client.call("POST", "/x", body={"a": 1})
    assert down.value.code == 0

    client._api.get.side_effect = None
    client._api.get.return_value = None  # the SDK's answer to an HTTP error
    with pytest.raises(TuyaError):
        await client.call("GET", "/x")


@pytest.mark.asyncio
async def test_the_sign_in_gives_a_qr_then_keeps_the_session(kv, mocker):
    login = MagicMock()
    login.qr_code.return_value = {"success": True, "result": {"qrcode": "Q1"}}
    login.login_result.side_effect = [
        (False, {"code": 1}),
        (True, {"t": 5, "uid": "u", "expire_time": 7200, "access_token": "a", "refresh_token": "r",
                "endpoint": "https://apigw.tuyaeu.com", "terminal_id": "T", "username": "me"}),
    ]  # fmt: skip
    mocker.patch.object(tuya_client, "LoginControl", return_value=login)

    text = await tuya_client.qr("U1")
    assert text == QR_PREFIX + "Q1"
    assert await tuya_client.session() is None

    made = await tuya_client.wait("U1", text, timeout_s=5, poll_s=0)
    assert made is not None and made["endpoint"] == "https://apigw.tuyaeu.com"
    assert login.login_result.call_args.args == ("Q1", tuya_client.CLIENT_ID, "U1")
    kept = await tuya_client.session()
    assert kept is not None and kept["token_info"]["refresh_token"] == "r"

    await tuya_client.sign_out()
    assert await tuya_client.session() is None


@pytest.mark.asyncio
async def test_a_refused_qr_and_a_scan_that_never_came(kv, mocker):
    login = MagicMock()
    login.qr_code.return_value = {"success": False, "code": 1106, "msg": "bad user code"}
    login.login_result.return_value = (False, {})
    mocker.patch.object(tuya_client, "LoginControl", return_value=login)

    with pytest.raises(TuyaError):
        await tuya_client.qr("bad")
    assert await tuya_client.wait("U1", QR_PREFIX + "Q", timeout_s=0.05, poll_s=0.01) is None
    assert "tuya" not in kv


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
    # The homes, each home's devices, then each device's specification once.
    assert cloud.calls.count("/v1.0/m/life/ha/home/devices") == 2

    await lights.read()
    assert cloud.calls.count("/v1.0/m/life/ha/home/devices") == 2  # kept CACHE_S seconds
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

    colour = {"code": "colour_data_v2", "value": json.dumps({"h": 120, "s": 500, "v": 500})}
    assert cloud.commands[0] == ("s1", [{"code": "work_mode", "value": "colour"}, colour])
    # In colour mode the brightness is the colour's v.
    assert cloud.commands[1] == (
        "s1",
        [{"code": "colour_data_v2", "value": json.dumps({"h": 240, "s": 1000, "v": 200})}],
    )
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


@pytest.mark.asyncio
async def test_no_sign_in_no_lights(kv):
    tuya.forget()
    assert await tuya.lights() is None
    kv["tuya"] = dict(SESSION)
    first = await tuya.lights()
    assert first is not None and await tuya.lights() is first  # one per process, until forget()
    tuya.forget()
