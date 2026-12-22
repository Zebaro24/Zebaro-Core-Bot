---
owns: The analytics contract — how visits and events of the owner's services reach the bot, and what is kept.
not:  How the site collects them (its docs/02-architecture.md) · which services exist (app/modules/analytics/registry.py)
code: app/modules/analytics/**
---

# Analytics — contract

Every browser and every service sends its events to one public address, `https://zebaro.dev/api/z`. The
site's server adds what it knows about the sender and passes the event on to the bot, which owns the
rules and the data.

Owner: the bot. Consumers: Zebaro-Core-Site (`src/app/api/z/route.ts`, `public/z.js`, `src/features/stats/`) and, for
reading only, Zebaro-Core-MCP (`app/modules/stats/`). Each keeps a verbatim copy of this file in
`docs/contracts/analytics.md`.

**Compatibility:** changes only add. The bot ignores fields it does not know.

## Access

- `POST http://zebaro-core-bot:8000/analytics/event` — **inside the compose network only**. A request that
  came through the public tunnel carries `Cf-Connecting-Ip` and gets `404`.
- `Authorization: Bearer <token>` — the site's `ANALYTICS_TOKEN` = the bot's `SITE_ANALYTICS_TOKEN`. Wrong,
  missing or unset on the bot → `401`, before the body is read.
- The site's `ANALYTICS_ENDPOINT` is the URL above.

## Body

```json
{"origin": "https://zebaro.dev", "key": null, "ip": "203.0.113.7", "agent": "Mozilla/5.0 …", "country": "AT",
 "event": {"name": "view", "path": "/work/bento", "source": "linkedin.com", "ref": "cv-python",
           "utm": {"source": "djinni"}, "lang": "en-GB", "props": {}}}
```

| Field | Rules |
| --- | --- |
| `origin` | the browser's `Origin`; must be a domain of a service in the registry |
| `key` | instead of `origin`, for a service without a site: its own key. The registry keeps the key's SHA-256 |
| `ip` | the visitor's address (`cf-connecting-ip`): hashed, never stored, never logged |
| `agent` | the visitor's `User-Agent`: tells bots, device, browser; not stored |
| `country` | `cf-ipcountry`, two letters; anything else is kept as unknown |
| `event.name` | `view`, or an event the registry lists for this service: `^[a-z][a-z0-9_]{0,39}$` |
| `event.path` | starts with `/`; the query and the hash are cut off |
| `event.source` | the referring page's host, without `www.`; the service's own domain is dropped |
| `event.ref`, `event.utm` | cut at 64 characters; of `utm` only source, medium, campaign, term, content |
| `event.lang` | the browser's language, kept as `en` |
| `event.props` | up to 8 of text (≤ 100), number, true/false; keys `^[a-z][a-z0-9_]{0,23}$` |
| `event.user` | only with `key`: the service's own id of a person, kept only as the day's hash |

The whole body is at most 8 KB.

## The address bar

`z.js` reads `ref` and `utm_*` while it loads and never changes the address. Each site takes them out of its own
address bar after that, so that a copied link does not carry the mark to someone else, and does it even when
`z.js` is blocked. Other parameters and the hash stay as they are. zebaro.dev: `src/lib/clean-address.ts`;
Bento: on its side. `z.js` must have run first: a site that cleans earlier loses the mark.

## Answers

| Status | When |
| --- | --- |
| `202 {"counted": true}` | kept |
| `202 {"counted": false}` | a bot (the `crawler-user-agents` list, or no User-Agent): nothing is kept |
| `401` | the site's token |
| `403` | the origin or the key belongs to no service |
| `404` | came through the tunnel |
| `413` | too large |
| `422` | a field does not validate, or the service has no such event |
| `429` | over 120 events a minute from one address (or one service with a key), or 600 from one service |
| `503` | the database is unavailable; the event is lost |

## Reading

`POST /analytics/stats`, the same access, plus `X-Session: <session>` of the signed-in owner (`login.md`): the
bot checks it itself, so a mistake on the site opens nothing. `403` — not signed in, `404` — no such service.

```json
{"service": "bento", "days": 30, "field": "ref", "value": "cv-python"}
```

- `service` missing → the overview: every service on its own, the links and how many people did something
  (`acted`; `service` is the one most of them came to), the way from the site to each service. There is no sum over services.
- `days`: 1, 7, 30, or 0 for all time (no `before`, as in a period whose
  predecessor began before the service was counted). The series is by hours for one day, by weeks
  over 62 days, else by days (`period.unit`). Today's totals are compared with yesterday up to the same time.
- `field` + `value` keep whole people — everything they did that day: `ref`, `source`, `path`, `country`,
  `device`, `lang`; an empty value is "unknown". A mark belongs to the person on every service.
- A person counts once in each table, by their first known value; funnel steps are nested.
- For the site also `projects` (by slug; `interested` opened the page or followed the link, `followed` of them
  followed it, `goal` — everyone who reached the service's goal, those who came past the site too; null for a project that is
  not a service) and `applications`: the owner's job applications in the columns of
  the series. For a service that sends them, `snapshot`.

### For the MCP

`GET /analytics/report?service=&days=&field=&value=` — the same answer for the owner's MCP server
(Zebaro-Core-MCP, `app/clients/bot_api.py`, tools `stats_*`), inside the compose network, with the token of the Jobs
API (`JOBS_API_TOKEN`) instead of a session. An unknown service → `404` in the Jobs API's error format, `code:
unknown_service`, with the names of the known ones in `message`; `422` — a wrong parameter.

## Snapshot — what a service says about itself

`POST https://zebaro.dev/api/snapshot`, `Authorization: Bearer <the service's key>`, JSON up to 256 KB. The site
passes it on to `POST /analytics/snapshot` as `{"key", "snapshot"}`. `202`, or `401` without a key, `403` for an
unknown one, `413`, `422`, `429` (over 10 a minute), `503`.

```json
{"metrics": [{"key": "clients", "title": "Клиенты", "value": 14}, {"key": "active", "title": "Активны за 7 дней", "value": 9}],
 "chart": "active",
 "funnel": [{"title": "Создал аккаунт", "value": 14}, {"title": "Вернулся через неделю", "value": 9}],
 "columns": [{"key": "spaces", "title": "Пространства"}, {"key": "tasks", "title": "Задачи"}],
 "people": [{"name": "@anna", "last_active": "2026-12-22", "values": {"spaces": 3, "tasks": 214}}]}
```

- The service names its own numbers and columns; the dashboard shows what comes, titles in Russian. Up to
  12 metrics, 6 steps, 8 columns, 500 people; keys `^[a-z][a-z0-9_]{0,23}$`, titles to 40 characters.
- `metrics` is required; `chart` names the metric drawn by weeks.
- **Counts only**: never the content of what people keep there. The people are signed-in accounts, and nothing
  ties them to the anonymous visitors.
- Send it once an hour, whole each time. The day's last totals are kept for 24 months, the list of people only as last
  sent: whoever deleted the account is gone with the next one.

## What is kept

One row an event in `analytics_events`: time, day (Europe/Berlin), service, event, path, source, ref, utm,
country, device, browser, language, props, visitor. Rows older than 24 months are deleted every night.

**The visitor** is 16 hex of HMAC-SHA256(salt of the day, address + User-Agent); an IPv6 address counts by its
/64. The salt is shared by all services, so within a day CV → zebaro.dev → Bento's demo is one visitor.
It changes at midnight in Berlin and the old one is overwritten: the same person tomorrow is a new visitor,
and "visitors in 30 days" is a sum over days.

A visitor who opted out (the `zbr_skip=1` cookie on `.zebaro.dev`, set on zebaro.dev's `/privacy`) is not sent at
all, from any site; the owner leaves out his own browsers the same way.

## Services

The registry's `slug` is the project's slug on zebaro.dev (`/work/<slug>`); the site itself is `zebaro-dev`.

| Service | Domain | Events besides `view` |
| --- | --- | --- |
| `zebaro-dev` | `zebaro.dev` | `cv_download` · `contact_sent` · `project_open` (`project`, `kind`: demo, repo, video) |
| `bento` | `bento.zebaro.dev` | `demo_start` (`locale`) |

A new service: an entry in the registry, a row here, and the script's line on its pages.
