---
paths:
  - 'app/modules/**'
  - 'app/core/**'
  - 'migrations/**'
  - 'docker-compose.yml'
  - 'Dockerfile'
---

# Modules, storage, infrastructure

One package per domain in `app/modules/<x>/`: its core at the top, its interface parts in `tg/`,
`api.py`, `webhook.py` (`interfaces.md`). **A module's core never imports its `tg/`, `api.py` or
`webhook.py`, nor `app/interfaces/`.** `app/core/` knows no module.

```
core/             config (settings), version, sql (SQLAlchemy, kv), scheduler, playwright (the browser
                  container), service_manager + base_service/base_infrastructure, format_memory/format_time
modules/
  docker/         DockerManager, DockerProject, DockerContainer
  github/         the GitHub App: client (JWT, installation token), events (payload → event, pure), store (SQL:
                  repos, levels, forum topics, live messages), service (receive → deliver, given by tg/main.py)
  jobs/           service, models (the tables), store (the vacancies in SQL as documents), container (Job),
                  text, extract, keywords;
                  collect/  parser, urls, listeners/, home (PC proxy), search_window (LinkedIn), runs (the day's
                            run figures per board, kv `job_day:<date>`: the 👀 message's head, the digest's `sources`)
                  select/   filter (tiers; its words and limits in rules), dedup, cv (3 CVs: routing, fit), letters
                  status/   status (writes), reasons, journal (SQL), silence (S3), backfill
                  report/   query (the Jobs API's reads: filters, cursor), funnel, events (the funnel by=event), digest (+ market, mine), words
  site_contact/   zebaro.dev contact form: model + rate limit (POST /site/contact)
  notify/         Claude's notifications: model + SQL records of live messages (/notify, tg/notifications.py)
  spotify/        family plan: monobank client, sync, ledger (pure), schedule, report
  vpn/            wg-easy API client, addresses 10.0.0.x, profiles, traffic, installer/ (EXE)
  speedtest/      SpeedTestManager (speed.cloudflare.com over httpx)
  tuya/           the owner's Smart Life devices through the Tuya cloud: client (Tuya's device-sharing SDK,
                  the Home Assistant sign-in: QR scanned in Smart Life, session in kv `tuya`), lights
                  (every home's devices, each one's codes, ranges and modes from its specification; "all";
                  what was sent held over the cloud's late status; the watch's hidden devices and main
                  sensor in kv `tuya_watch`; a lamp's zones by product in ZONES), app (the Smart Life
                  app's own API for DPs the sharing API lacks — the zones: code mailed, session in kv
                  `tuya_app`), tg/ (/tuya = /home: one card edited in place — the lights, a tap switches
                  one; the watch's devices; the sign-in step by step)
  watch/          the owner's watch: service (short dicts over docker's DockerManager, as the Telegram
                  Docker screen), jobs (the day and the funnel, over jobs' runs and report) + /watch/*
                  routes (lights through tuya/)
```

- **GitHub**: one App webhook for every repo of the account, no hook per repo; the service never imports an
  interface — Telegram delivery is `modules/github/tg/notifications.py`, HTML `modules/github/tg/formatters.py`.
- **Vacancy status**: every write (API, buttons, the bot) goes through
  `modules/jobs/status/status.py:write_status` — one conditional update + a `history` event in one
  transaction (`store.update`); Telegram follows via `tg_sync` (table `job_sync`,
  `modules/jobs/tg/notifications/status.py`), never inside the write. Design: `docs/design/status-write.md`.
- **CVs**: `modules/jobs/select/cv.py` (skills, titles, salaries) and `letters.py` mirror the owner's
  CVs in `D:\Work\Career\CV\Upload` and the letters in `Job-Search/cover-letters.md` — a CV or letter
  edit there is an edit here.
- **ServiceManager**: singleton with cascade logic — disabling infra disables dependent services;
  disabling all consumers disables the infra. State in `services.json` (path from
  `SERVICES_STATE_FILE`; in Docker `state/services.json`, because a bind-mounted missing file turns into
  a directory). Scheduler jobs are paused/resumed by the service, not removed.
- **Playwright**: the Python package in `poetry.lock` and the image in `docker-compose.yml` move
  together (major.minor) — `tests/test_playwright_version.py` checks it.
- **VPN**: wg-easy runs with `network_mode: host` (10.0.0.1 = the server), API on `172.17.0.1:51821`
  (the bot reaches it as `host.docker.internal`); the bot owns wg-easy's firewall hooks (`HOOK_POST_UP`
  in `modules/vpn/client.py`): `iptables-nft`, because `iptables` in the image is legacy and the host
  is nftables, plus a DROP that keeps VPN peers off the panel. `GET /api/client/{id}` has no
  handshake/traffic: read clients from the list. `WG_VERSION` in `modules/vpn/installer.py` and
  `ARG WG_VERSION` in `Dockerfile` move together — `tests/test_vpn_installer_version.py`. `install.bat`
  is shipped with CRLF (built in code).
- **SQL** (PostgreSQL in compose, SQLite in the tests — `tests/conftest.py:sql_db`): storage is SQLAlchemy
  models + an Alembic revision (`migrations/`, `render_as_batch` for SQLite); the bot upgrades to head at
  start; `tests/modules/spotify` checks migrations match the models. Money in kopecks, time as Unix int —
  except the vacancies (`UtcDateTime`, naive UTC with milliseconds, as they came from MongoDB). Queries use
  what both engines do the same; `TEST_DATABASE_URL=postgresql+asyncpg://…` runs the tests on PostgreSQL.
- **The Jobs API, `/site/contact` and the Watch API are contracts** (consumers: MCP, the site, the
  watch): a change starts in `../docs/contracts.md` — this side first, then the consumer.
