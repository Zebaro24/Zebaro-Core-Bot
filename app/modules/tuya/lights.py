"""The owner's lights and climate sensors in Smart Life, read and switched through the Tuya cloud
(the device-sharing API the owner signed in to: client.py).

Nothing is listed by hand: the devices are whatever the linked Smart Life account has (bulbs, strips,
temperature/humidity sensors), so a new bulb shows up by itself. Each device's codes and ranges come
from its own specification (`bright_value_v2` 10–1000 on one bulb, `bright_value` 25–255 on another;
a sensor's temperature in tenths) — read once per device and kept.

"All" is a light made here: every light at once. Whether Tuya's cloud sees the groups made in the
Smart Life app is not documented, so the group is not taken from there.

A read is kept CACHE_S seconds: the watch asks often, and the devices of every home come with their
status (one call for the homes, one per home). Nothing here knows HTTP routes.
"""

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.modules.tuya import client as tuya_client
from app.modules.tuya.client import TuyaClient, TuyaError

logger = logging.getLogger("tuya.lights")

# Smart Life categories: lights and strips, and the temperature/humidity sensor.
LIGHTS = {"dj": "bulb", "xdd": "bulb", "fwd": "bulb", "dd": "strip", "dc": "strip"}
SENSORS = {"wsdcg"}
ALL = "all"
CACHE_S = 15


class UnknownLight(Exception):
    pass


@dataclass
class Spec:
    """Which codes a device answers to, and their ranges."""

    switch: str | None = None
    bright: str | None = None
    bright_min: int = 10
    bright_max: int = 1000
    colour: str | None = None
    mode: str | None = None
    temp: str | None = None
    temp_scale: int = 1
    humidity: str | None = None
    humidity_scale: int = 0
    battery: str | None = None
    codes: set[str] = field(default_factory=set)


def _values(item: dict[str, Any]) -> dict[str, Any]:
    raw = item.get("values")
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _first(codes: set[str], *choices: str) -> str | None:
    return next((c for c in choices if c in codes), None)


def spec_of(spec: dict[str, Any] | None, status: list[dict[str, Any]]) -> Spec:
    """A device's Spec from its specification (functions + status), or from its status codes alone
    with the usual ranges when the specification could not be read."""
    items = {}
    for item in [*(spec or {}).get("status", []), *(spec or {}).get("functions", [])]:
        items[item.get("code")] = _values(item)
    codes = set(items) | {s.get("code") for s in status}
    s = Spec(codes={c for c in codes if c})
    s.switch = _first(s.codes, "switch_led", "switch", "switch_1")
    s.bright = _first(s.codes, "bright_value_v2", "bright_value")
    if s.bright:
        default = (10, 1000) if s.bright.endswith("_v2") else (25, 255)
        s.bright_min = int(items.get(s.bright, {}).get("min", default[0]))
        s.bright_max = int(items.get(s.bright, {}).get("max", default[1]))
    s.colour = _first(s.codes, "colour_data_v2", "colour_data")
    s.mode = _first(s.codes, "work_mode")
    s.temp = _first(s.codes, "va_temperature", "temp_current")
    s.temp_scale = int(items.get(s.temp, {}).get("scale", 1)) if s.temp else 1
    s.humidity = _first(s.codes, "va_humidity", "humidity_value")
    s.humidity_scale = int(items.get(s.humidity, {}).get("scale", 0)) if s.humidity else 0
    s.battery = _first(s.codes, "battery_percentage", "va_battery")
    return s


def _colour(value: Any) -> dict[str, int] | None:
    try:
        data = json.loads(value) if isinstance(value, str) else value
        return {"h": int(data["h"]), "s": int(data["s"]), "v": int(data["v"])}
    except (ValueError, KeyError, TypeError):
        return None


def _percent(value: int, low: int, high: int) -> int:
    return max(0, min(100, round((value - low) * 100 / (high - low)))) if high > low else 0


def _raw(percent: int, low: int, high: int) -> int:
    return round(low + (high - low) * max(1, min(100, percent)) / 100)


class Lights:
    def __init__(self, client: TuyaClient) -> None:
        self.client = client
        self._specs: dict[str, Spec] = {}
        self._read: list[dict[str, Any]] = []
        self._read_at = 0.0

    async def _devices(self) -> list[dict[str, Any]]:
        """The devices of every home of the account, with their status; kept CACHE_S seconds."""
        if self._read and time.monotonic() - self._read_at < CACHE_S:
            return self._read
        devices: list[dict[str, Any]] = []
        for home in await self.client.call("GET", "/v1.0/m/life/users/homes") or []:
            found = await self.client.call("GET", "/v1.0/m/life/ha/home/devices", {"homeId": str(home["ownerId"])})
            devices.extend(found or [])
        self._read, self._read_at = devices, time.monotonic()
        return devices

    async def _spec(self, device: dict[str, Any]) -> Spec:
        known = self._specs.get(device["id"])
        if known:
            return known
        try:
            spec = await self.client.call("GET", f"/v1.1/m/life/{device['id']}/specifications")
        except TuyaError as e:
            logger.warning("No specification for %s (%s): the usual ranges", device.get("name"), e)
            spec = None
        made = spec_of(spec, device.get("status") or [])
        if spec is not None:
            self._specs[device["id"]] = made
        return made

    async def _light(self, device: dict[str, Any]) -> dict[str, Any]:
        s = await self._spec(device)
        status = {item["code"]: item.get("value") for item in device.get("status") or []}
        colour = _colour(status.get(s.colour)) if s.colour else None
        in_colour = status.get(s.mode) == "colour" and colour is not None
        if in_colour and colour:
            bright = round(colour["v"] / 10)
        elif s.bright and status.get(s.bright) is not None:
            bright = _percent(int(status[s.bright]), s.bright_min, s.bright_max)
        else:
            bright = None
        return {
            "id": device["id"],
            "name": device.get("name") or device["id"],
            "kind": LIGHTS[device["category"]],
            "online": bool(device.get("online")),
            "on": bool(status.get(s.switch)) if s.switch else False,
            "bright": bright,
            "colour": {"h": colour["h"], "s": round(colour["s"] / 10)} if in_colour and colour else None,
            "can_colour": s.colour is not None,
        }

    async def _sensor(self, device: dict[str, Any]) -> dict[str, Any]:
        s = await self._spec(device)
        status = {item["code"]: item.get("value") for item in device.get("status") or []}

        def scaled(code: str | None, scale: int) -> float | None:
            value = status.get(code) if code else None
            return round(value / 10**scale, 1) if isinstance(value, int | float) else None

        return {
            "id": device["id"],
            "name": device.get("name") or device["id"],
            "online": bool(device.get("online")),
            "temp": scaled(s.temp, s.temp_scale),
            "humidity": scaled(s.humidity, s.humidity_scale),
            "battery": status.get(s.battery) if s.battery else None,
        }

    async def read(self) -> dict[str, Any]:
        """Sensors, then "all" and every light by name."""
        devices = await self._devices()
        lights = [await self._light(d) for d in devices if d.get("category") in LIGHTS]
        lights.sort(key=lambda light: str(light["name"]).lower())
        sensors = [await self._sensor(d) for d in devices if d.get("category") in SENSORS]
        everyone = {
            "id": ALL,
            "name": ALL,
            "kind": ALL,
            "online": any(light["online"] for light in lights),
            "on": any(light["on"] for light in lights),
            "bright": None,
            "colour": None,
            "can_colour": any(light["can_colour"] for light in lights),
        }
        return {"sensors": sensors, "lights": ([everyone] if len(lights) > 1 else []) + lights}

    async def _commands(self, device: dict[str, Any], on: bool | None, bright: int | None,
                        colour: dict[str, int] | None, white: bool) -> list[dict[str, Any]]:  # fmt: skip
        s = await self._spec(device)
        status = {item["code"]: item.get("value") for item in device.get("status") or []}
        commands: list[dict[str, Any]] = []
        if on is not None and s.switch:
            commands.append({"code": s.switch, "value": on})
        if colour is not None and s.colour:
            # Its brightness kept: the colour's own `v` is the brightness in colour mode.
            current = _colour(status.get(s.colour))
            level = bright if bright is not None else round(current["v"] / 10) if current else 100
            value = {"h": colour["h"] % 360, "s": max(0, min(100, colour["s"])) * 10, "v": max(10, level * 10)}
            if s.mode:
                commands.append({"code": s.mode, "value": "colour"})
            commands.append({"code": s.colour, "value": json.dumps(value)})
        elif bright is not None:
            if status.get(s.mode) == "colour" and s.colour and not white:
                current = _colour(status.get(s.colour)) or {"h": 0, "s": 0, "v": 1000}
                commands.append({"code": s.colour, "value": json.dumps({**current, "v": max(10, bright * 10)})})
            elif s.bright:
                commands.append({"code": s.bright, "value": _raw(bright, s.bright_min, s.bright_max)})
        if white and s.mode:
            commands.append({"code": s.mode, "value": "white"})
        return commands

    async def set(self, light_id: str, *, on: bool | None = None, bright: int | None = None,
                  colour: dict[str, int] | None = None, white: bool = False) -> dict[str, Any]:  # fmt: skip
        """Switch one light, or every one ("all"); answer the lights as read() does, read again."""
        devices = [d for d in await self._devices() if d.get("category") in LIGHTS]
        targets = devices if light_id == ALL else [d for d in devices if d["id"] == light_id]
        if not targets:
            raise UnknownLight(light_id)
        for device in targets:
            commands = await self._commands(device, on, bright, colour, white)
            if commands:
                await self.client.call("POST", f"/v1.1/m/thing/{device['id']}/commands", body={"commands": commands})
        self._read_at = 0.0  # what was just sent is read back, not the cache
        return await self.read()


_lights: Lights | None = None


async def lights() -> Lights | None:
    """The one Lights of the process; None until the owner signs in (/tuya in Telegram)."""
    global _lights
    if _lights is None:
        session = await tuya_client.session()
        if session is None:
            return None
        _lights = Lights(TuyaClient(session))
    return _lights


def forget() -> None:
    """After a sign-in or sign-out: the next lights() reads the session again."""
    global _lights
    _lights = None
