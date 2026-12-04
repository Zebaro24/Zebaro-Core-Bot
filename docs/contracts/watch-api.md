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
{"at": 1796320000, "server": {"up": 32, "total": 33, "problems": ["Neko"]}}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `at` | int | Unix seconds when the bot built it |
| `server` | object \| null | containers running / all; `problems` — projects with **part** of their containers down, by name (all of them down is a project stopped on purpose; an on-demand container at rest is not down, see below); `null` — Docker unreachable |

**On demand:** a container with restart policy `no` (compose `restart: "no"`) is started by hand or
by another bot — the Minecraft servers the mc-manager bot starts. Stopped is its rest: it never makes
its project a problem.

## `GET /watch/server` — projects

```json
{"up": 32, "total": 33, "ram": {"used": 3120, "total": 7940}, "cpu": 12.4, "problems": ["Neko"],
 "asleep": ["Starter-Minecraft"], "projects": [{"name": "Zebaro-Core", "up": 4, "total": 4, "ram": 412, "cpu": 1.2}]}
```

Projects in the bot's order: working ones first, the heaviest on top, a project with nothing running
last. `asleep` — projects with an on-demand container at rest, by name. Reads every container's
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

## `POST /watch/server/restart` — restart one container

```json
{"name": "zebaro-core-mcp"}
```

`name`: 1–128 characters of Docker's name pattern `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`.

| Status | When |
| --- | --- |
| `200 {"name": "zebaro-core-mcp", "running": true, "uptime": 2}` | restarted (waits up to 10 s for it to stop) |
| `401` | token |
| `404` | no such container |
| `409` | the bot's own container — it would cut its own answer off |
| `422` | the body does not validate |
| `429` | more than 30 restarts in an hour |
| `503` | Docker refused or is unreachable |
