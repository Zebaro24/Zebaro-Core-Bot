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

**Compatibility:** changes only add — fields, routes, modules. The watch ignores fields it does not
know; a new module is a new `/watch/<module>` route and a new key in `glance`.

Errors are FastAPI's `{"detail": "…"}`; a body that does not validate is `422`.

## `GET /watch/glance` — one look

What the widget and the card show, in one answer. A source that fails is `null`, never an error.

```json
{"at": 1796320000, "server": {"up": 11, "total": 12}}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `at` | int | Unix seconds when the bot built it |
| `server` | object \| null | containers running / all; `null` — Docker unreachable |

## `GET /watch/server` — containers

```json
{"up": 11, "total": 12, "containers": [
  {"name": "zebaro-core-bot", "project": "Zebaro-Core", "running": true}]}
```

Every container on the server, sorted by `project`, then `name`. `project` is the compose project
(title case), or the container's own name when it has none. `503` — Docker unreachable.

## `POST /watch/server/restart` — restart one

```json
{"name": "zebaro-core-mcp"}
```

`name`: 1–128 characters of Docker's name pattern `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`, a container name
from `/watch/server`.

| Status | When |
| --- | --- |
| `200 {"name": "zebaro-core-mcp", "running": true}` | restarted (waits up to 10 s for it to stop) |
| `401` | token |
| `404` | no such container |
| `409` | the bot's own container — it would cut its own answer off |
| `422` | the body does not validate |
| `429` | more than 30 restarts in an hour |
| `503` | Docker refused or is unreachable |
