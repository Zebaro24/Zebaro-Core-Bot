---
owns: The Watch API — what the owner's watch asks the bot and what it gets back.
not:  How the watch draws it (Zebaro-Core-Watch) · Docker itself (app/modules/docker)
---

# Watch API — contract

The owner's Amazfit watch (`Zebaro-Core-Watch`) never reaches the internet itself: a page asks the
side service in the Zepp app on the phone over Bluetooth, and the side service calls this API.
Every answer is short JSON — Bluetooth carries ~1.7 KB/s.

Owner: the bot (`app/modules/watch/`). Consumer: the watch's side service (`app-side/`), which keeps a
mirror of this file in `docs/contracts/watch-api.md`.

## Access

`https://bot.zebaro.dev/watch/…` — public, through the tunnel. `Authorization: Bearer <WATCH_API_TOKEN>`;
the watch keeps the token in its settings in Zepp. No token, a wrong one, or an unset
`WATCH_API_TOKEN` on the bot → `401 {"detail": "…"}`, before the body is read.

**Compatibility:** while the watch app is the only consumer and ships with the bot, a change may
reshape a route; the mirror and the watch move in the same session. Unknown fields are ignored.

Errors are FastAPI's `{"detail": "…"}`; a body that does not validate is `422`.

The server is read as the bot's Docker screen in Telegram reads it (`app/modules/docker`): the same
projects (compose project in title case, or a container's own name without one), the same order and
the same figures. RAM is in MB, CPU in percent of one core, uptime in seconds (`0` — not running).

## `GET /watch/glance` — one look

What the widget and the card show. Fast: no per-container stats. A source that fails is `null`.

```json
{"at": 1796320000, "server": {"up": 32, "total": 33, "problems": ["Neko"]},
 "jobs": {"hot": 3, "review": 4, "alert": false}, "lights": {"temp": 21.5, "humidity": 40.0}}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `at` | int | Unix seconds when the bot built it |
| `server` | object \| null | containers running / all; `problems` — projects with **part** of their containers down, by name (all of them down is a project stopped on purpose; a container at rest is not down, see below); `null` — Docker unreachable |
| `jobs` | object \| null | vacancies the bot sent and the owner has not decided, found in the last 7 days: `hot` 🔥 (on target), `review` 👀 (partial matches); `alert` — today's search broke (see `/watch/jobs`); `null` — the database unreachable |
| `lights` | object \| null | the room's climate from the sensor `/tuya` puts first: `temp` °C, `humidity` % (each `null` when not reported); `null` — Smart Life not signed in, or slower than 4 s (the glance never waits longer) |

**Down or at rest:** down is only what Docker cannot keep up — a crash loop (`restarting`), a `dead`
container, one under restart policy `on-failure` that exited with an error. Docker brings back by
itself a container that dies under `always` / `unless-stopped`, so one of those standing stopped was
stopped by hand: at rest. So is a stopped container with policy `no` (compose `restart: "no"`, started
by hand or by another bot — the Minecraft servers the mc-manager bot starts; `on_demand` below). A
container at rest never makes its project a problem.

## `GET /watch/server` — projects

```json
{"up": 32, "total": 33, "ram": {"used": 3120, "total": 7940}, "cpu": 12.4, "problems": ["Neko"],
 "asleep": ["Starter-Minecraft"], "projects": [{"name": "Zebaro-Core", "up": 4, "total": 4, "ram": 412, "cpu": 1.2}]}
```

Projects in the bot's order: working ones first, the heaviest on top, a project with nothing running
last. `asleep` — projects with a container at rest (on demand, or stopped by hand), by name. Reads every container's
stats: about two seconds. `503` — Docker unreachable.

## `GET /watch/server/projects/{name}` — one project

```json
{"name": "Zebaro-Core", "up": 4, "total": 4, "ram": 412, "cpu": 1.2, "containers": [
  {"name": "zebaro-core-bot", "running": true, "ram": 180, "cpu": 0.5, "uptime": 3600, "on_demand": false,
   "self": true}]}
```

`name` as `/watch/server` gives it. Containers running first, then by name. `on_demand` — restart
policy `no`: stopped is its rest, not a failure. `self` — the bot's own
container: the watch offers no restart for it. `404` — no such project; `503` — Docker unreachable.

## `GET /watch/server/containers/{name}` — one container in full

```json
{"name": "zebaro-core-mcp", "project": "Zebaro-Core", "running": true, "on_demand": false, "self": false,
 "ram": 180, "ram_total": 7940, "cpu": 0.5, "uptime": 3600, "restarts": 2, "ports": ["8000"],
 "image": "ghcr.io/owner/zebaro-core-mcp:0.9.0"}
```

`ram_total` — the server's memory, MB (a container's share of it). `restarts` — Docker's restart count;
`ports` — host ports published (`"51820/udp"` for anything not TCP). A stopped container: `ram`, `cpu`,
`uptime` are `0`. `404` — no such container; `503` — Docker unreachable.

## `POST /watch/server/restart` · `/stop` · `/start` — act on one container

```json
{"name": "zebaro-core-mcp"}
```

`name`: 1–128 characters of Docker's name pattern `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`. The answer is the
container in full, as `GET /watch/server/containers/{name}` gives it, after the action.

| Status | When |
| --- | --- |
| `200 {container}` | done (restart and stop wait up to 10 s for it to stop) |
| `401` | token |
| `404` | no such container |
| `409` | the bot's own container — it would cut its own answer off |
| `422` | the body does not validate |
| `429` | more than 30 actions in an hour, all three together |
| `503` | Docker refused or is unreachable |

## `GET /watch/jobs` — the job search today

```json
{"today": {"runs": 5, "last_run": "14:10", "cards": 312, "new": 41, "filtered": 35, "hot": 3, "review": 3,
           "down": null, "broken": [], "skipped": []},
 "waiting": {"hot": 3, "review": 4},
 "chart": {"hot": [2, 4, 1, 0, 3, 5, 2, 6, 3, 1, 0, 4, 2, 3], "applied": [1, 2, 0, …], "answers": [0, 0, 1, …]}}
```

`today` — the owner's day so far, the figures heading the 👀 message in Telegram: `cards` distinct cards
seen, `new` stored, `filtered` turned down by the filter, `hot` / `review` sent as 🔥 / 👀, `last_run`
local `HH:MM`. `down` — why the search itself failed: `browser` (down every run), `crash`, `boards` (none
opened), or `null`; `broken` — boards whose pages loaded with no card; `skipped` — boards left for the
home PC. Before the day's first run: `runs` 0 and zeros. `waiting` as in the glance. `chart` — the
last 14 of the owner's days, oldest first, today last, a count per day: `hot` 🔥 vacancies (by when
found), `applied` applications (when the status became applied), `answers` an employer's reply,
interview or offer (when it came). `503` — the database unreachable.

## `GET /watch/jobs/stats?days=7` — the funnel of a period

```json
{"days": 7, "found": 820, "filtered": 610, "sent": 210, "applied": 34, "replied": 6, "interview": 2,
 "offer": 0, "reply_rate": 0.176}
```

`days` 0–3650, `0` — all time; vacancies found in the period, as the Jobs API's `/jobs/funnel`:
`applied`…`offer` — how many reached the stage; `reply_rate` — replied / applied, `null` with none
applied. `503` — the database unreachable.

## `GET /watch/lights` — the lights and the climate sensors

The owner's Smart Life devices through the Tuya cloud (`app/modules/tuya`): whatever the account the
bot is signed in to has (`/tuya` in Telegram, a QR scanned in Smart Life), every home, nothing listed by
hand — but the devices the owner hid in `/tuya`. A read is kept 15 s; a change just sent shows at once
(held over the cloud's answers for 20 s, as the cloud reports a change seconds late).

```json
{"sensors": [{"id": "bf31…", "name": "Датчик", "online": true, "temp": 22.4, "humidity": 48.0, "battery": 80}],
 "lights": [{"id": "all", "name": "all", "kind": "all", "online": true, "on": true, "bright": null, "colour": null,
             "can_colour": true, "mode": null, "modes": ["white", "colour"], "warm": null, "can_warm": true},
            {"id": "bf12…", "name": "Прикроватная", "kind": "strip", "online": true, "on": true, "bright": 3,
             "colour": {"h": 280, "s": 100}, "can_colour": true,
             "mode": "colour", "modes": ["white", "colour", "scene", "music"], "warm": 100, "can_warm": true,
             "zones": [{"id": "dome", "on": true, "bright": 50, "preset": 1},
                       {"id": "sides", "on": true, "bright": 60, "colour": {"h": 280, "s": 100}},
                       {"id": "down", "on": false, "bright": 70, "warm": 80}]}]}
```

| Field | Meaning |
| --- | --- |
| `sensors[]` | temperature/humidity sensors (Tuya category `wsdcg`): `temp` °C, `humidity` %, `battery` % — each `null` when the device does not report it; a sleeping battery sensor reports its last values. The one chosen in `/tuya` (⭐) first |
| `lights[]` | `all` first when there are two or more lights — every reachable light at once, made by the bot (`on`: any reachable is on; `online`: any is reachable); then bulbs (`kind` `bulb`) and strips (`strip`) by name |
| `bright` | 0–100, each device's own range mapped (in colour mode: the colour's brightness); `null` — unknown, or a scene's own |
| `colour` | `{h 0–360, s 0–100}` in colour mode, `null` otherwise; `can_colour` — the device takes a colour |
| `mode`, `modes` | the light's mode now — `white`, `colour`, `scene`, `music` or `null` — and those it has |
| `warm`, `can_warm` | the white's warmth, 0 cold … 100 warm (`null` — the device has none) |
| `zones` | only a lamp whose parts switch on their own (the bedside lamp), and only while the bot is signed in to the Smart Life app too (`/tuya` → «🔑 Вход» → zones); left out otherwise. Each: `id` `dome` / `sides` / `down`, `on`, and what it has — `bright` 0–100; `preset` the dome's light 1–8 (1 red, 2 green, 3 blue, 4 yellow, 5 magenta, 6 cyan, 7 white, 8 orange); `colour` `{h, s}` (the sides); `warm` (the white down). The lamp's own `on` is the whole lamp |

`503` — the bot is not signed in to Smart Life; `502 {"detail": "Tuya: <code> <message>"}` — Tuya
refused or is unreachable (a sign-in it no longer takes: `/tuya` again).

## `POST /watch/lights/{id}` — switch one light, or `all`

```json
{"on": true, "bright": 40, "colour": {"h": 120, "s": 50}, "white": false, "warm": 70, "mode": "scene"}
```

With `zone` (`dome`, `sides`, `down`) the change goes to that zone of a lamp with `zones` only: `on`
switches the zone (on also puts the whole lamp on), `bright`, `warm` (down), `colour` (sides), `preset`
1–8 (the dome) — what the zone does not have is dropped; `mode` and `white` are ignored. `404` — a light
without zones; `502 {"detail": "Smart Life app: <code> <message>"}` — not signed in to the app
(`/tuya` → «🔑 Вход» → zones) or it refused.

Any field left out stays as it is: `on`; `bright` 1–100; `colour` switches to colour mode with that
hue and saturation (its brightness kept unless `bright` is given); `white: true` back to white; `warm`
0–100 sets the white's warmth and switches to white (with a `colour` in the same body, the colour wins
and `warm` is dropped); `mode` one of `white`, `colour`, `scene`, `music` (ignored by a device without
it); in a scene or music mode `bright` is dropped — the scene keeps its own. `all` skips the lights the
owner hid and those Smart Life cannot reach and goes on past one
that refuses — it fails only when every one did. The answer is `GET /watch/lights`, with the change
in it. `404` — no such light (a sensor is not a
light); `422` — the body does not validate; `429` — more than 300 changes in an hour; `502` / `503` as
above.
