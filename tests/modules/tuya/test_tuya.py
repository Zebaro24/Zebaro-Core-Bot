import json
import sys
from typing import Any
from unittest.mock import AsyncMock, MagicMock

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
    # In colour mode the brightness is the colour's v — of the colour just sent, not the cloud's stale one.
    assert cloud.commands[1] == (
        "s1",
        [{"code": "colour_data_v2", "value": json.dumps({"h": 120, "s": 500, "v": 200})}],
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


# --- modes, warmth, old colour scales (the bedside lamp, 07.12.2026) --------------------------------

LAMP = {"id": "l1", "name": "Прикроватная", "category": "dd", "online": True,
        "status": _status(switch_led=True, work_mode="colour", bright_value=604, temp_value=0,
                          colour_data=json.dumps({"h": 280, "s": 1000, "v": 30}))}  # fmt: skip
OLD_RGB = {"id": "r1", "name": "Старая лента", "category": "dd", "online": True,
           "status": _status(switch_led=True, work_mode="colour",
                             colour_data=json.dumps({"h": 0, "s": 255, "v": 128}))}  # fmt: skip
OFFLINE = {"id": "o1", "name": "Лампочка 1", "category": "dj", "online": False,
           "status": _status(switch_led=True, bright_value_v2=200)}  # fmt: skip
COLOUR_1000 = {"h": {"min": 0, "max": 360}, "s": {"min": 0, "max": 1000}, "v": {"min": 0, "max": 1000}}
SPECS["l1"] = {
    "functions": [
        {"code": "work_mode", "type": "Enum", "values": json.dumps({"range": ["white", "colour", "scene", "music"]})},
        {"code": "bright_value", "type": "Integer", "values": json.dumps({"min": 10, "max": 1000})},
        {"code": "temp_value", "type": "Integer", "values": json.dumps({"min": 0, "max": 1000})},
        {"code": "colour_data", "type": "Json", "values": json.dumps(COLOUR_1000)},
    ],
    "status": [],
}
SPECS["r1"] = _spec()  # colour_data with no ranges: the old 0–255
SPECS["o1"] = _spec(bright_value_v2={"min": 10, "max": 1000})


@pytest.mark.asyncio
async def test_a_lamp_says_its_mode_modes_and_warmth():
    lights, _ = _lights([LAMP, OLD_RGB])

    lamp = next(x for x in (await lights.read())["lights"] if x["id"] == "l1")

    assert lamp["mode"] == "colour" and lamp["modes"] == ["white", "colour", "scene", "music"]
    assert lamp["bright"] == 3  # its colour's v 30 of 1000: the dome is dim
    assert lamp["colour"] == {"h": 280, "s": 100}
    assert lamp["can_warm"] and lamp["warm"] == 100  # temp_value 0 is Tuya's warmest
    old = next(x for x in (await lights.read())["lights"] if x["id"] == "r1")
    assert old["colour"] == {"h": 0, "s": 100} and old["bright"] == 50  # 255 and 128 of 255


@pytest.mark.asyncio
async def test_warmth_goes_to_white_and_a_mode_is_sent_as_is():
    lights, cloud = _lights([LAMP, OLD_RGB])

    await lights.set("l1", warm=25)
    await lights.set("l1", mode="scene")
    await lights.set("r1", colour={"h": 120, "s": 100}, bright=50)

    assert cloud.commands[0] == ("l1", [{"code": "work_mode", "value": "white"}, {"code": "temp_value", "value": 750}])
    assert cloud.commands[1] == ("l1", [{"code": "work_mode", "value": "scene"}])
    # The old strip's colour in its own 0–255.
    assert cloud.commands[2][1][-1] == {"code": "colour_data", "value": json.dumps({"h": 120, "s": 255, "v": 128})}


@pytest.mark.asyncio
async def test_what_was_sent_shows_at_once():
    lights, _ = _lights([LAMP, OLD_RGB])

    got = await lights.set("l1", on=False)

    assert next(x for x in got["lights"] if x["id"] == "l1")["on"] is False  # the cloud still says on


@pytest.mark.asyncio
async def test_all_skips_the_unreachable_and_survives_one_refusal():
    lights, cloud = _lights([BULB, OFFLINE, STRIP, LAMP])
    real = cloud.call

    async def flaky(method, path, query=None, body=None):
        if path.endswith("/s1/commands"):
            raise TuyaError(2008, "device offline")
        return await real(method, path, query, body)

    cloud.call = flaky  # type: ignore[method-assign]

    got = await lights.set("all", on=False)

    assert sorted(device for device, _ in cloud.commands) == ["b1", "l1"]  # not the offline one; s1 refused
    assert "lights" in got
    everyone = got["lights"][0]
    assert everyone["id"] == "all" and everyone["online"]


@pytest.mark.asyncio
async def test_hidden_devices_stay_off_the_watch_and_the_chosen_sensor_comes_first(kv):
    second = {**SENSOR, "id": "t2", "name": "Балкон"}
    SPECS["t2"] = SPECS["t1"]
    lights, _ = _lights([BULB, STRIP, SENSOR, second])

    await tuya.set_hidden("s1", True)
    await tuya.set_sensor("t2")
    got = await lights.read()

    assert [x["id"] for x in got["lights"]] == ["b1"]  # one light left: no "all"
    assert [x["id"] for x in got["sensors"]] == ["t2", "t1"]
    listed = await lights.devices()
    assert {x["id"]: x["hidden"] for x in listed}["s1"] is True
    assert [x["id"] for x in (await lights.read(everything=True))["lights"]] == ["all", "b1", "s1"]
    await tuya.set_hidden("s1", False)
    assert "s1" in [x["id"] for x in (await lights.read())["lights"]]


@pytest.mark.asyncio
async def test_a_scene_keeps_its_brightness_and_all_leaves_the_hidden_alone(kv):
    lights, cloud = _lights([BULB, STRIP, LAMP])

    await lights.set("l1", mode="scene", bright=40)
    await tuya.set_hidden("s1", True)
    await lights.set("all", on=True)

    assert cloud.commands[0] == ("l1", [{"code": "work_mode", "value": "scene"}])
    assert sorted(device for device, _ in cloud.commands[1:]) == ["b1", "l1"]


# --- zones through the Smart Life app's API (the bedside lamp, 08.12.2026) ----------------------------

from app.modules.tuya import app as tuya_app  # noqa: E402

ZONED = {**LAMP, "product_id": "qjfe3uha8xfvn99b"}
LAMP_DPS = {"20": True, "101": True, "102": False, "103": True, "104": "8", "110": 505,
            "22": 1000, "23": 0, "24": "0118" "03e8" "01f4"}  # fmt: skip


@pytest.mark.asyncio
async def test_a_zoned_lamp_reads_its_zones_from_the_app(mocker):
    mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(return_value=dict(LAMP_DPS)))
    lights, _ = _lights([ZONED, OLD_RGB])

    lamp = next(x for x in (await lights.read())["lights"] if x["id"] == "l1")

    assert lamp["zones"] == [
        {"id": "dome", "on": True, "bright": 50, "preset": 8},
        {"id": "sides", "on": False, "bright": 50, "colour": {"h": 280, "s": 100}},
        {"id": "down", "on": True, "bright": 100, "warm": 100},
    ]
    assert "zones" not in next(x for x in (await lights.read())["lights"] if x["id"] == "r1")


@pytest.mark.asyncio
async def test_a_zone_change_goes_to_the_app_by_dp_and_shows_at_once(mocker):
    mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(return_value=dict(LAMP_DPS)))
    publish = mocker.patch.object(tuya.tuya_app, "publish", AsyncMock())
    lights, cloud = _lights([ZONED])

    got = await lights.set("l1", zone="sides", on=True, colour={"h": 0, "s": 100})
    await lights.set("l1", zone="dome", preset=3, bright=10)
    await lights.set("l1", zone="down", on=False)

    assert publish.await_args_list[0].args == ("l1", {"102": True, "20": True, "24": "000003e801f4"})
    assert publish.await_args_list[1].args == ("l1", {"110": 109, "104": "3"})
    assert publish.await_args_list[2].args == ("l1", {"103": False})
    assert not cloud.commands  # nothing through the sharing API
    sides = next(z for z in next(x for x in got["lights"] if x["id"] == "l1")["zones"] if z["id"] == "sides")
    assert sides["on"] is True and sides["colour"] == {"h": 0, "s": 100}  # the app still says off and purple


@pytest.mark.asyncio
async def test_a_zoned_lamp_switched_whole_shows_its_zones_dark_at_once(mocker):
    mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(return_value=dict(LAMP_DPS)))
    lights, cloud = _lights([ZONED])

    got = await lights.set("l1", on=False)  # the app still reads it on

    lamp = next(x for x in got["lights"] if x["id"] == "l1")
    assert cloud.commands  # the whole lamp through the sharing API
    assert lamp["on"] is False
    assert [z["on"] for z in lamp["zones"]] == [False, False, False]


@pytest.mark.asyncio
async def test_without_the_app_the_lamp_is_plain_and_a_zone_is_refused(mocker):
    mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(return_value=None))
    mocker.patch.object(tuya.tuya_app, "publish", AsyncMock(side_effect=tuya_app.AppError("signed_out", "")))
    lights, _ = _lights([ZONED, OLD_RGB])

    assert "zones" not in next(x for x in (await lights.read())["lights"] if x["id"] == "l1")
    with pytest.raises(tuya_app.AppError):
        await lights.set("l1", zone="dome", on=True)
    with pytest.raises(tuya.UnknownLight):
        await lights.set("r1", zone="dome", on=True)


def _answer(body: dict[str, Any]) -> MagicMock:
    return MagicMock(json=MagicMock(return_value=body))


@pytest.mark.asyncio
async def test_the_app_sign_in_mails_a_code_then_keeps_the_session_and_drops_an_expired_one(kv, mocker):
    post = mocker.patch(
        "httpx.AsyncClient.post",
        AsyncMock(side_effect=[
            _answer({"success": True, "result": True}),
            _answer({"success": True, "result": {"sid": "S1", "domain": {"mobileApiUrl": "https://a1.tuyaeu.com"}}}),
            _answer({"success": True, "result": {"dps": {"101": True}}}),
            _answer({"success": False, "errorCode": "USER_SESSION_INVALID", "errorMsg": "gone"}),
        ]),
    )  # fmt: skip

    with pytest.raises(tuya_app.AppError):
        await tuya_app.sign_in("123456")  # no code asked for yet
    await tuya_app.send_code("me@example.com")
    await tuya_app.sign_in("123456")

    assert kv["tuya_app"]["sid"] == "S1" and kv["tuya_app"]["endpoint"] == "https://a1.tuyaeu.com/api.json"
    assert await tuya_app.dps("l1") == {"101": True}
    sent = post.await_args_list[1].kwargs["data"]
    assert json.loads(sent["postData"])["code"] == "123456" and sent["sign"] == tuya_app.sign(
        {k: v for k, v in sent.items() if k != "sign"}
    )
    with pytest.raises(tuya_app.AppError):
        await tuya_app.dps("l1")
    assert await tuya_app.session() is None  # Tuya no longer takes it: signed out


@pytest.mark.asyncio
async def test_a_failing_app_read_leaves_the_lamp_plain_and_is_asked_once_a_while(mocker):
    dps = mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(side_effect=AttributeError("odd answer")))
    lights, _ = _lights([ZONED, OLD_RGB])

    first = await lights.read()
    await lights.read()

    assert "zones" not in next(x for x in first["lights"] if x["id"] == "l1")
    assert dps.await_count == 1  # the failure kept, not asked again on every read


# --- /tuya: the one card ------------------------------------------------------------------------------

from app.modules.tuya.tg import formatters as tuya_text  # noqa: E402
from app.modules.tuya.tg import handlers as tuya_tg  # noqa: E402
from app.modules.tuya.tg.keyboards import TuyaCallback, home_kb  # noqa: E402


@pytest.mark.asyncio
async def test_the_home_card_shows_every_light_and_a_button_switches_one(kv, mocker):
    mocker.patch.object(tuya.tuya_app, "dps", AsyncMock(return_value=dict(LAMP_DPS)))
    lights, cloud = _lights([BULB, STRIP, ZONED, SENSOR])
    mocker.patch.object(tuya_tg.lights, "lights", AsyncMock(return_value=lights))
    await tuya.set_hidden("s1", True)

    read = await lights.read(everything=True)
    html = tuya_text.format_home({"username": "me"}, {"email": "a@b.c"}, read, {"s1"})
    kb = home_kb(read, signed_in=True)

    assert "горит 3 из 3" in html and "Лента 🙈" in html and "синий" in html
    assert "купол ✓ · бока — · низ ✓" in html and "<b>22.4°</b> · 48%" in html
    toggles = [
        b for row in kb.inline_keyboard for b in row if TuyaCallback.unpack(str(b.callback_data)).action == "toggle"
    ]
    assert [b.text for b in toggles] == ["🟢 Лампа кухня", "🟢 Лента", "🟢 Прикроватная"]
    assert any(b.text == "🌑 Выключить всё" for row in kb.inline_keyboard for b in row)

    said = await tuya_tg._switch("b1", "")
    assert said == "🌑 Лампа кухня: выключен"
    assert cloud.commands[-1][0] == "b1"


def test_the_card_asks_to_sign_in_when_not_signed_in():
    html = tuya_text.format_home(None, None, None, set())
    kb = home_kb(None, signed_in=False)

    assert "не подключён" in html
    assert [TuyaCallback.unpack(str(b.callback_data)).action for row in kb.inline_keyboard for b in row] == ["signin"]
