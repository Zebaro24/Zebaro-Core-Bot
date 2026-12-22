---
paths:
  - 'app/modules/**'
---

# Modules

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
  analytics/      visits and events of the owner's sites: registry (the one list of services: domains, events,
                  key hashes), models (the event as sent and as kept), agent (bots, device, browser), service
                  (the day's salt in kv `analytics_salt`, the visitor's hash, 24 months of keeping), report (the dashboard: people = visitor + day), snapshot (a service's own
                  numbers and people, the nightly clean-up), access (who may call: the site's server, the MCP)
  login/          the owner's sign-in to zebaro.dev through the bot: service (requests in memory, sessions as
                  SHA-256 in SQL), tg/ (/start login_<id>, the owner's tap) + /login/* routes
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
- **The Jobs API, `/site/contact`, `/analytics/*` and the Watch API are contracts** (consumers: MCP, the site, the
  watch): a change starts in `../docs/contracts.md` — this side first, then the consumer.

Storage, the service manager, Playwright and the VPN's server side: `infra.md`. Vacancy status
writes and the CVs: `jobs.md`.
