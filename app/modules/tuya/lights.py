"""The owner's lights and climate sensors in Smart Life, read and switched through the Tuya cloud
(the device-sharing API the owner signed in to: client.py).

Nothing is listed by hand: the devices are whatever the linked Smart Life account has (bulbs, strips,
temperature/humidity sensors), so a new bulb shows up by itself. Each device's codes and ranges come
from its own specification (`bright_value_v2` 10–1000 on one bulb, `bright_value` 25–255 on another;
a colour's saturation and value 0–1000 or 0–255; a sensor's temperature in tenths) — read once per
device and kept.

A light has modes (`work_mode`): white — with its warmth when it has `temp_value` — colour, a scene.

A lamp with zones has them as DPs of its own, which this API does not carry (the bedside lamp: its
dome, sides and white down each on their own switch, the dome's brightness and eight lights — recorded
on the LAN while the owner pressed through Smart Life, 08.12.2026). Such a lamp is laid out in ZONES by
its product; its zones are read and set through the Smart Life app's API (app.py), when the owner has
signed in to it. Without that sign-in the lamp is a plain light.

"All" is a light made here: every reachable light at once. Whether Tuya's cloud sees the groups made
in the Smart Life app is not documented, so the group is not taken from there.

A read is kept CACHE_S seconds: the watch asks often, and the devices of every home come with their
status (one call for the homes, one per home). A command is applied to what was read at once and
held over the cloud's answers for SENT_HOLD_S: Tuya's cloud reports a change seconds after it, and a
read straight after a tap showed the old state. The owner hides devices from the watch and picks its
sensor in /tuya (kv `tuya_watch`). Nothing here knows HTTP routes.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.core import sql
from app.modules.tuya import app as tuya_app
from app.modules.tuya import client as tuya_client
from app.modules.tuya.client import TuyaClient, TuyaError

logger = logging.getLogger("tuya.lights")

# Smart Life categories: lights and strips, and the temperature/humidity sensor.
LIGHTS = {"dj": "bulb", "xdd": "bulb", "fwd": "bulb", "dd": "strip", "dc": "strip"}
SENSORS = {"wsdcg"}
ALL = "all"
CACHE_S = 15
SENT_HOLD_S = 20
# The modes the watch speaks of, as Tuya names them.
MODES = ("white", "colour", "scene", "music")
PREFS_KEY = "tuya_watch"

# Lamps with zones, by Smart Life product id: each zone's DPs by number as the app sends them. `bright`
# and `warm`: (dp, min, max); `colour`: a dp of hhhhssssvvvv hex, s and v 0–1000; `preset`: the dome's
# lights "1"…"8". `master` is the whole lamp's switch, put on with any zone.
ZONES: dict[str, dict[str, Any]] = {
    # "smart table lamp" — the bedside lamp ("Smart aurora desk lamp" in its box).
    "qjfe3uha8xfvn99b": {
        "master": "20",
        "zones": [
            {"id": "dome", "switch": "101", "bright": ("110", 10, 1000), "preset": "104"},
            {"id": "sides", "switch": "102", "colour": "24"},
            {"id": "down", "switch": "103", "bright": ("22", 10, 1000), "warm": ("23", 0, 1000)},
        ],
    },
}
ZONE_IDS = ("dome", "sides", "down")
PRESETS = 8


class UnknownLight(Exception):
    pass


@dataclass
class Spec:
    """Which codes a device answers to, and their ranges."""

    switch: str | None = None
    bright: str | None = None
    bright_min: int = 10
    bright_max: int = 1000
    warm: str | None = None
    warm_min: int = 0
    warm_max: int = 1000
    colour: str | None = None
    colour_s_max: int = 1000
    colour_v_max: int = 1000
    mode: str | None = None
    modes: list[str] = field(default_factory=list)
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


def _range(items: dict[str, dict[str, Any]], code: str, default: tuple[int, int]) -> tuple[int, int]:
    values = items.get(code, {})
    try:
        return int(values.get("min", default[0])), int(values.get("max", default[1]))
    except (TypeError, ValueError):
        return default


def spec_of(spec: dict[str, Any] | None, status: list[dict[str, Any]]) -> Spec:
    """A device's Spec from its specification (functions + status), or from its status codes alone
    with the usual ranges when the specification could not be read."""
    items: dict[str, dict[str, Any]] = {}
    for item in [*(spec or {}).get("status", []), *(spec or {}).get("functions", [])]:
        items[item.get("code")] = _values(item)
    codes = set(items) | {s.get("code") for s in status}
    s = Spec(codes={c for c in codes if c})
    s.switch = _first(s.codes, "switch_led", "switch", "switch_1")
    s.bright = _first(s.codes, "bright_value_v2", "bright_value")
    if s.bright:
        s.bright_min, s.bright_max = _range(items, s.bright, (10, 1000) if s.bright.endswith("_v2") else (25, 255))
    s.warm = _first(s.codes, "temp_value_v2", "temp_value")
    if s.warm:
        s.warm_min, s.warm_max = _range(items, s.warm, (0, 1000) if s.warm.endswith("_v2") else (0, 255))
    s.colour = _first(s.codes, "colour_data_v2", "colour_data")
    if s.colour:
        # colour_data (v1) is 0–255 on old devices and 0–1000 on newer ones: the specification says.
        default = 1000 if s.colour.endswith("_v2") else 255
        ranges = items.get(s.colour, {})
        s.colour_s_max = _range(ranges, "s", (0, default))[1] or default
        s.colour_v_max = _range(ranges, "v", (0, default))[1] or default
    s.mode = _first(s.codes, "work_mode")
    if s.mode:
        declared = items.get(s.mode, {}).get("range") or []
        s.modes = [m for m in MODES if m in declared] or [m for m in ("white", "colour") if m != "colour" or s.colour]
    s.temp = _first(s.codes, "va_temperature", "temp_current")
    s.temp_scale = int(items.get(s.temp, {}).get("scale", 1)) if s.temp else 1
    s.humidity = _first(s.codes, "va_humidity", "humidity_value", "humidity_current", "humidity")
    s.humidity_scale = int(items.get(s.humidity, {}).get("scale", 0)) if s.humidity else 0
    s.battery = _first(s.codes, "battery_percentage", "va_battery")
    return s


def _colour(value: Any) -> dict[str, int] | None:
    try:
        data = json.loads(value) if isinstance(value, str) else value
        return {"h": int(data["h"]), "s": int(data["s"]), "v": int(data["v"])}
    except (ValueError, KeyError, TypeError):
        return None


def _hex_colour(value: Any) -> dict[str, int] | None:
    """A raw colour DP, hhhhssssvvvv in hex (h 0–360, s and v 0–1000)."""
    try:
        text = str(value)
        return {"h": int(text[0:4], 16), "s": int(text[4:8], 16), "v": int(text[8:12], 16)} if len(text) == 12 else None
    except ValueError:
        return None


def _to_hex(colour: dict[str, int]) -> str:
    return f"{colour['h'] % 360:04x}{max(0, min(1000, colour['s'])):04x}{max(0, min(1000, colour['v'])):04x}"


def _zones(layout: dict[str, Any], dps: dict[str, Any]) -> list[dict[str, Any]]:
    """The zones of a lamp as the watch reads them, from its raw DPs: a zone is lit only while the
    lamp's own switch is on too."""
    master = bool(dps.get(layout["master"], True))
    out = []
    for z in layout["zones"]:
        zone: dict[str, Any] = {"id": z["id"], "on": master and bool(dps.get(z["switch"]))}
        if "bright" in z and dps.get(z["bright"][0]) is not None:
            code, low, high = z["bright"]
            zone["bright"] = _percent(int(dps[code]), low, high)
        if "warm" in z and dps.get(z["warm"][0]) is not None:
            code, low, high = z["warm"]
            zone["warm"] = 100 - _percent(int(dps[code]), low, high)
        if "colour" in z:
            c = _hex_colour(dps.get(z["colour"]))
            if c:
                zone["bright"] = _percent(c["v"], 0, 1000)
                zone["colour"] = {"h": c["h"], "s": _percent(c["s"], 0, 1000)}
        if "preset" in z:
            try:
                zone["preset"] = int(str(dps.get(z["preset"])))
            except (TypeError, ValueError):
                zone["preset"] = None
        out.append(zone)
    return out


def zone_dps(layout: dict[str, Any], zone_id: str, change: dict[str, Any], dps: dict[str, Any]) -> dict[str, Any]:
    """The DPs that make `change` on one zone: on, bright, warm, colour, preset — what it has."""
    z = next((one for one in layout["zones"] if one["id"] == zone_id), None)
    if z is None:
        raise UnknownLight(zone_id)
    on, bright, warm = change.get("on"), change.get("bright"), change.get("warm")
    colour, preset = change.get("colour"), change.get("preset")
    out: dict[str, Any] = {}
    if on is not None:
        out[z["switch"]] = on
        if on:
            out[layout["master"]] = True
    if bright is not None and "bright" in z:
        code, low, high = z["bright"]
        out[code] = _raw(bright, low, high)
    if warm is not None and "warm" in z:
        code, low, high = z["warm"]
        out[code] = round(low + (high - low) * (100 - max(0, min(100, warm))) / 100)
    if "colour" in z and (colour is not None or bright is not None):
        now = _hex_colour(dps.get(z["colour"])) or {"h": 0, "s": 1000, "v": 1000}
        if colour is not None:
            now = {**now, "h": colour["h"], "s": round(max(0, min(100, colour["s"])) * 10)}
        if bright is not None:
            now = {**now, "v": max(10, round(max(1, min(100, bright)) * 10))}
        out[z["colour"]] = _to_hex(now)
    if preset is not None and "preset" in z:
        out[z["preset"]] = str(max(1, min(PRESETS, preset)))
    return out


def _percent(value: int, low: int, high: int) -> int:
    return max(0, min(100, round((value - low) * 100 / (high - low)))) if high > low else 0


def _raw(percent: int, low: int, high: int) -> int:
    return round(low + (high - low) * max(1, min(100, percent)) / 100)


async def prefs() -> dict[str, Any]:
    """The owner's choices for the watch: `hidden` device ids, the `sensor` shown first."""
    try:
        return await sql.kv_get(PREFS_KEY) or {}
    except Exception:
        logger.warning("No watch preferences for the lights", exc_info=True)
        return {}


async def set_hidden(device_id: str, hidden: bool) -> None:
    """Raises when the kv cannot be read: a fallback to nothing would wipe the other hidden ones."""
    current = set((await sql.kv_get(PREFS_KEY) or {}).get("hidden") or [])
    current = current | {device_id} if hidden else current - {device_id}
    await sql.kv_merge(PREFS_KEY, {"hidden": sorted(current)})


async def set_sensor(device_id: str) -> None:
    await sql.kv_merge(PREFS_KEY, {"sensor": device_id})


class Lights:
    def __init__(self, client: TuyaClient) -> None:
        self.client = client
        self._specs: dict[str, Spec] = {}
        self._read: list[dict[str, Any]] = []
        self._read_at = 0.0
        # device id → code → (value sent, when): laid over the cloud's status until it catches up.
        self._sent: dict[str, dict[str, tuple[Any, float]]] = {}
        # A zoned lamp's raw DPs through the app's API (device id → (dps, when)), and what was sent
        # there, held as above.
        self._dps: dict[str, tuple[dict[str, Any] | None, float]] = {}
        self._sent_dps: dict[str, dict[str, tuple[Any, float]]] = {}

    async def _raw_dps(self, device: dict[str, Any]) -> dict[str, Any] | None:
        """A zoned lamp's DPs by number (kept CACHE_S), what was sent laid over; None without the
        app's sign-in or when it does not answer."""
        kept = self._dps.get(device["id"])
        if kept and time.monotonic() - kept[1] < CACHE_S:
            found: dict[str, Any] | None = kept[0]
        else:
            # Any failure is "no zones" — and kept as long as an answer would be, so a Smart Life
            # that does not answer costs one wait in CACHE_S, not one per read.
            try:
                found = await tuya_app.dps(device["id"])
            except Exception as e:
                logger.warning("No zones for %s: %s", device.get("name"), e)
                found = None
            self._dps[device["id"]] = (found, time.monotonic())
        if found is None:
            return None
        out = dict(found)
        now = time.monotonic()
        held = self._sent_dps.get(device["id"], {})
        for dp, (value, at) in list(held.items()):
            if now - at < SENT_HOLD_S:
                out[dp] = value
            else:
                del held[dp]
        return out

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

    def _status(self, device: dict[str, Any]) -> dict[str, Any]:
        """The device's status as read, with what was sent to it lately laid over it."""
        status = {item["code"]: item.get("value") for item in device.get("status") or []}
        now = time.monotonic()
        held = self._sent.get(device["id"], {})
        for code, (value, at) in list(held.items()):
            if now - at < SENT_HOLD_S:
                status[code] = value
            else:
                del held[code]
        return status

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
        status = self._status(device)
        colour = _colour(status.get(s.colour)) if s.colour else None
        mode = status.get(s.mode) if s.mode else None
        in_colour = mode == "colour" and colour is not None
        if in_colour and colour:
            bright: int | None = _percent(colour["v"], 0, s.colour_v_max)
        elif mode in ("scene", "music"):
            bright = None  # a scene keeps its own brightness
        elif s.bright and status.get(s.bright) is not None:
            bright = _percent(int(status[s.bright]), s.bright_min, s.bright_max)
        else:
            bright = None
        warm = None
        if s.warm and status.get(s.warm) is not None:
            # Tuya's temperature runs from warm (min) to cold (max); the watch speaks of warmth.
            warm = 100 - _percent(int(status[s.warm]), s.warm_min, s.warm_max)
        return {
            "id": device["id"],
            "name": device.get("name") or device["id"],
            "kind": LIGHTS[device["category"]],
            "online": bool(device.get("online")),
            "on": bool(status.get(s.switch)) if s.switch else False,
            "bright": bright,
            "colour": {"h": colour["h"], "s": _percent(colour["s"], 0, s.colour_s_max)}
            if in_colour and colour
            else None,
            "can_colour": s.colour is not None,
            "mode": mode if mode in MODES else None,
            "modes": s.modes,
            "warm": warm,
            "can_warm": s.warm is not None,
            **await self._zoned(device),
        }

    async def _zoned(self, device: dict[str, Any]) -> dict[str, Any]:
        """`zones` for a lamp laid out in ZONES whose DPs the app's API gives; nothing otherwise."""
        layout = ZONES.get(str(device.get("product_id")))
        if layout is None or not device.get("online"):
            return {}
        dps = await self._raw_dps(device)
        if dps is None:
            return {}
        try:
            # The lamp's own switch as the app reads it: the sharing API's status lags behind a zone
            # just switched there.
            return {"zones": _zones(layout, dps), "on": bool(dps.get(layout["master"], False))}
        except (TypeError, ValueError) as e:
            logger.warning("Zones of %s unreadable: %s", device.get("name"), e)
            return {}

    async def _sensor(self, device: dict[str, Any]) -> dict[str, Any]:
        s = await self._spec(device)
        status = self._status(device)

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

    async def read(self, everything: bool = False) -> dict[str, Any]:
        """Sensors (the chosen one first), then "all" and every light by name — without those the
        owner hid from the watch, unless `everything`."""
        chosen = await prefs()
        hidden = set() if everything else set(chosen.get("hidden") or [])
        devices = [d for d in await self._devices() if d["id"] not in hidden]
        lights = [await self._light(d) for d in devices if d.get("category") in LIGHTS]
        lights.sort(key=lambda light: str(light["name"]).lower())
        sensors = [await self._sensor(d) for d in devices if d.get("category") in SENSORS]
        sensors.sort(key=lambda sensor: sensor["id"] != chosen.get("sensor"))
        reachable = [light for light in lights if light["online"]]
        everyone = {
            "id": ALL,
            "name": ALL,
            "kind": ALL,
            "online": bool(reachable),
            "on": any(light["on"] for light in reachable),
            "bright": None,
            "colour": None,
            "can_colour": any(light["can_colour"] for light in reachable),
            "mode": None,
            "modes": [m for m in ("white", "colour") if any(m in light["modes"] for light in reachable)],
            "warm": None,
            "can_warm": any(light["can_warm"] for light in reachable),
        }
        return {"sensors": sensors, "lights": ([everyone] if len(lights) > 1 else []) + lights}

    async def climate(self) -> dict[str, Any] | None:
        """The sensor the watch shows first (chosen in /tuya, else the first): temp and humidity — for
        the glance, without the lights (no zone read through the app's API)."""
        chosen = await prefs()
        hidden = set(chosen.get("hidden") or [])
        sensors = [d for d in await self._devices() if d.get("category") in SENSORS and d["id"] not in hidden]
        if not sensors:
            return None
        sensors.sort(key=lambda d: d["id"] != chosen.get("sensor"))
        s = await self._sensor(sensors[0])
        return {"temp": s["temp"], "humidity": s["humidity"]}

    async def devices(self) -> list[dict[str, Any]]:
        """Every light and sensor, hidden ones too, with what /tuya shows of each."""
        chosen = await prefs()
        hidden = set(chosen.get("hidden") or [])
        out = []
        for d in await self._devices():
            if d.get("category") not in LIGHTS and d.get("category") not in SENSORS:
                continue
            s = await self._spec(d)
            out.append({
                "id": d["id"],
                "name": d.get("name") or d["id"],
                "sensor": d.get("category") in SENSORS,
                "product": d.get("product_name") or "",
                "online": bool(d.get("online")),
                "hidden": d["id"] in hidden,
                "main": d["id"] == chosen.get("sensor"),
                "modes": s.modes,
                "can_warm": s.warm is not None,
                "can_colour": s.colour is not None,
            })  # fmt: skip
        out.sort(key=lambda x: (not x["sensor"], str(x["name"]).lower()))
        return out

    async def _commands(self, device: dict[str, Any], change: dict[str, Any]) -> list[dict[str, Any]]:
        s = await self._spec(device)
        status = self._status(device)
        on, bright, colour, white = change.get("on"), change.get("bright"), change.get("colour"), change.get("white")
        warm, mode = change.get("warm"), change.get("mode")
        commands: list[dict[str, Any]] = []
        if on is not None and s.switch:
            commands.append({"code": s.switch, "value": on})
        current = _colour(status.get(s.colour)) if s.colour else None
        if colour is not None and s.colour:
            # Its brightness kept: the colour's own `v` is the brightness in colour mode.
            level = bright if bright is not None else _percent(current["v"], 0, s.colour_v_max) if current else 100
            value = {
                "h": colour["h"] % 360,
                "s": round(max(0, min(100, colour["s"])) * s.colour_s_max / 100),
                "v": max(round(s.colour_v_max / 100), round(level * s.colour_v_max / 100)),
            }
            if s.mode:
                commands.append({"code": s.mode, "value": "colour"})
            commands.append({"code": s.colour, "value": json.dumps(value)})
        else:
            # The mode goes first: some firmware ignores a white's warmth sent while still in colour.
            if warm is not None and s.warm:
                white = True
            if white and s.mode:
                commands.append({"code": s.mode, "value": "white"})
            elif mode and s.mode and mode in s.modes:
                commands.append({"code": s.mode, "value": mode})
            if warm is not None and s.warm:
                # warm 100 → Tuya's min (warm), 0 → its max (cold).
                raw = round(s.warm_min + (s.warm_max - s.warm_min) * (100 - max(0, min(100, warm))) / 100)
                commands.append({"code": s.warm, "value": raw})
            effective = "white" if white else mode or (status.get(s.mode) if s.mode else None)
            # A scene keeps its own brightness: bright_value would throw most lamps back to white.
            if bright is not None and effective not in ("scene", "music"):
                if effective == "colour" and s.colour:
                    base = current or {"h": 0, "s": 0, "v": s.colour_v_max}
                    v = max(round(s.colour_v_max / 100), round(bright * s.colour_v_max / 100))
                    commands.append({"code": s.colour, "value": json.dumps({**base, "v": v})})
                elif s.bright:
                    commands.append({"code": s.bright, "value": _raw(bright, s.bright_min, s.bright_max)})
        return commands

    async def _send(self, device: dict[str, Any], change: dict[str, Any]) -> None:
        commands = await self._commands(device, change)
        if not commands:
            return
        await self.client.call("POST", f"/v1.1/m/thing/{device['id']}/commands", body={"commands": commands})
        held = self._sent.setdefault(device["id"], {})
        for c in commands:
            held[c["code"]] = (c["value"], time.monotonic())

    async def set_zone(self, device: dict[str, Any], zone: str, change: dict[str, Any]) -> None:
        """One zone of a zoned lamp, through the app's API; raises UnknownLight for a lamp or zone
        without one, AppError when the app's sign-in is missing or refused."""
        layout = ZONES.get(str(device.get("product_id")))
        if layout is None:
            raise UnknownLight(f"{device['id']}:{zone}")
        values = zone_dps(layout, zone, change, await self._raw_dps(device) or {})
        if not values:
            return
        await tuya_app.publish(device["id"], values)
        self._dps.pop(device["id"], None)  # a sign-in just made, or a lamp back: read it again
        held = self._sent_dps.setdefault(device["id"], {})
        for dp, value in values.items():
            held[dp] = (value, time.monotonic())

    def _sent_master(self, device: dict[str, Any], on: bool | None) -> None:
        """A zoned lamp switched as a whole: its zones are read again, the switch held as sent."""
        layout = ZONES.get(str(device.get("product_id")))
        if layout is None or on is None:
            return
        self._dps.pop(device["id"], None)
        self._sent_dps.setdefault(device["id"], {})[layout["master"]] = (on, time.monotonic())

    async def set(self, light_id: str, *, on: bool | None = None, bright: int | None = None,
                  colour: dict[str, int] | None = None, white: bool = False, warm: int | None = None,
                  mode: str | None = None, zone: str | None = None,
                  preset: int | None = None) -> dict[str, Any]:  # fmt: skip
        """Switch one light, or every reachable one ("all"), or one zone of a zoned lamp; answer the
        lights as read() does, with what was just sent already in it. "All" goes on when one light
        fails: it fails only when every light did."""
        devices = [d for d in await self._devices() if d.get("category") in LIGHTS]
        if zone is not None:
            device = next((d for d in devices if d["id"] == light_id), None)
            if device is None:
                raise UnknownLight(light_id)
            change: dict[str, Any] = {"on": on, "bright": bright, "colour": colour, "warm": warm, "preset": preset}
            await self.set_zone(device, zone, change)
            return await self.read()
        if light_id == ALL:
            hidden = set((await prefs()).get("hidden") or [])
            targets = [d for d in devices if d["id"] not in hidden]
        else:
            targets = [d for d in devices if d["id"] == light_id]
        if not targets:
            raise UnknownLight(light_id)
        change = {"on": on, "bright": bright, "colour": colour, "white": white, "warm": warm, "mode": mode}
        if light_id != ALL:
            await self._send(targets[0], change)
            self._sent_master(targets[0], on)
            return await self.read()
        reachable = [d for d in targets if d.get("online")] or targets
        results = await asyncio.gather(*(self._send(d, change) for d in reachable), return_exceptions=True)
        failed = [r for r in results if isinstance(r, BaseException)]
        for device, result in zip(reachable, results, strict=True):
            if isinstance(result, BaseException):
                logger.warning("All lights: %s refused (%s)", device.get("name"), result)
            else:
                self._sent_master(device, on)
        if failed and len(failed) == len(reachable):
            raise failed[0]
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
