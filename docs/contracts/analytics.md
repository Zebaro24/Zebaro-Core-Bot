---
owns: The analytics contract — how visits and events of the owner's services reach the bot, and what is kept.
not:  How the site collects them (its docs/02-architecture.md) · which services exist (app/modules/analytics/registry.py)
code: app/modules/analytics/**
---

# Analytics — contract

Every browser and every service sends its events to one public address, `https://zebaro.dev/api/z`. The
site's server adds what it knows about the sender and passes the event on to the bot, which owns the
rules and the data.

Owner: the bot. Consumer: Zebaro-Core-Site, `src/app/api/z/route.ts` and `public/z.js` — it keeps a
verbatim copy of this file in `docs/contracts/analytics.md`.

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
