---
owns: The login contract — how the owner signs in to zebaro.dev through the Telegram bot.
not:  What the session opens (analytics.md → Reading) · the site's pages and cookies (its docs/02-architecture.md)
code: app/modules/login/**
---

# Login — contract

A first, simple version, for the owner only and for zebaro.dev only. It is not a shared sign-in: other services
must not accept this session. When several services need one account, this is replaced by an OpenID Connect
provider, not extended.

Owner: the bot. Consumer: Zebaro-Core-Site, `src/features/login/` — it keeps a verbatim copy of this file.

## The way in

1. The site calls `start` and shows `code`; the browser keeps `secret` in an HttpOnly cookie.
2. The button opens `link` — the bot with `/start login_<id>`. The bot shows the code, browser and country.
3. The owner compares the codes and taps «Войти» or «Отклонить». Nobody else's tap counts.
4. The site asks `poll` every two seconds; the first answer after the approval carries the session, once.

The link does not carry the secret: whoever sees or forwards it cannot collect the session. A link sent to the owner
by a stranger still needs the owner's tap — the code on the screen is there to tell it apart.

## Calls

`POST http://zebaro-core-bot:8000/login/*`, access as in `analytics.md`: the compose network, the site's token.

| Call | Body | Answer |
| --- | --- | --- |
| `start` | `ip`, `agent`, `country` | `{"secret", "code", "link"}` · `429` over 10 in 10 minutes from one address, 100 overall · `503` |
| `poll` | `token`: the secret | `{"state", "session"}`: `pending`, `denied`, `expired`, `approved` (only it has a session) |
| `out` | `token`: the session | `{"ok": true}` |

A request lives 5 minutes, in memory: after a restart of the bot, start again. A session lasts 30 days; the database
keeps its SHA-256 and the browser's name. The address is not kept.

The overall limit means a stranger with many addresses can hold up new sign-ins for ten minutes at a time; open sessions
keep working. Accepted for a first version with one owner.
