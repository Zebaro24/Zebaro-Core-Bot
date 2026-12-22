# Zebaro-Core-Bot

The owner's all-in-one bot: Telegram (server admin, Docker, job search), Discord, FastAPI for GitHub /
Telegram webhooks and the Jobs API, GitHub notifications. One process, one container on
`server.zebaro.dev`. Telegram texts are Russian (the product's language); the repo is English.

Worked on from the workspace (`../CLAUDE.md`). Name this repo in every call: `git -C Zebaro-Core-Bot …`,
`python Zebaro-Core-Bot/scripts/gate.py`.

| Need                                                          | Where                          |
| ------------------------------------------------------------- | ------------------------------ |
| Gate flags, review focus, tests, commits, release, production | `docs/operations.md`           |
| Rules for modules · jobs · storage/infra · Telegram/Discord/webhooks | `.claude/rules/` (load with those paths) |
| What the bot does, env variables                              | `README.md`                    |
| The Jobs API — **owned here**, mirrored in MCP                | `docs/contracts/jobs-api.md`   |
| The Notify API — **owned here**, called by the Claude harness | `docs/contracts/notify.md`     |
| `/site/contact` — **owned here**, mirrored in the site        | `docs/contracts/site-contact.md` |
| `/analytics/*` — **owned here**, mirrored in the site         | `docs/contracts/analytics.md` |
| `/login/*` — **owned here**, mirrored in the site             | `docs/contracts/login.md`      |
| The Watch API — **owned here**, mirrored in the watch         | `docs/contracts/watch-api.md`  |

## Layout

Entry point: `python -m app.main` (`scripts\dev.bat`) — Alembic to head, then `asyncio.gather`: Telegram +
FastAPI (webhooks, Jobs API, `/health`) + optional Discord.

```
app/core/          config (pydantic-settings; version from pyproject.toml), sql (SQLAlchemy: PostgreSQL in
                   compose, SQLite in tests; Json/UtcDateTime types, kv), scheduler (APScheduler, TZ),
                   playwright (the browser container), ServiceManager (state in services.json) — knows no module
app/modules/<x>/   one package per domain: its core at the top, tg/ (formatters, keyboards, handlers,
                   notifications), api.py (routes others call), webhook.py — analytics, docker, github, jobs, login, notify,
                   site_contact, speedtest, spotify, tuya, vpn, watch
app/interfaces/    assembly only: tg/main.py (routers, scheduler jobs), ds, webhooks/main.py (mounts the routes)
scripts/           gate.py (= CI), release.py, dev.bat, prod.bat, home_proxy.py (owner's PC)
```

## Rules everywhere

- **HTML for Telegram only in a module's `tg/formatters`**, never in its core. **A module's core never
  imports its `tg/`, `api.py`, `webhook.py` or `app/interfaces/`**; `app/core/` imports no module.
- **DB / Playwright degrade gracefully**: try/except with a fallback, never crash the bot.
- **Scheduler runs in local time** (`TZ`, default `Europe/Berlin`), not UTC.
- **Tests replace `app.core.config` with a mock at import time** — never read `settings` at module level in
  a way a `MagicMock` breaks.

## Commands

```bat
scripts\dev.bat infra        :: PostgreSQL + Playwright in Docker
scripts\dev.bat              :: the bot locally (DEBUG=True → polling)
scripts\prod.bat health      :: is production alive, which version (no SSH)
```

Known TODOs: `ds/commands/help.py` needs content; `event_handler.py` — `workflow_run` both branches do
the same thing.
