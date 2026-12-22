---
paths:
  - 'app/interfaces/**'
  - 'app/modules/*/tg/**'
  - 'app/modules/*/api.py'
  - 'app/modules/*/webhook.py'
---

# Interfaces: Telegram, Discord, webhooks

A module's own interface parts live in the module; `app/interfaces/` only assembles them and holds
what belongs to no module.

```
modules/<x>/tg/         formatters (HTML lives HERE, never in the module's core), keyboards, handlers,
                        callbacks, notifications — jobs/tg has formatters/, handlers/, notifications/ packages
modules/<x>/api.py      FastAPI routes a consumer calls: jobs (/jobs/*, Jobs API), notify (/notify),
                        site_contact (/site/contact), analytics (/analytics/*), login (/login/*), watch (/watch/*)
modules/<x>/webhook.py  incoming webhooks: github (/webhook/github), spotify (/webhook/monobank)
interfaces/
  tg/main.py            the dispatcher: includes every router, registers the scheduler jobs
  tg/handlers/          /start, /get_chat_id, admin/services (/services); middlewares/admin.py
  tg/commands.py, rich.py, keyboards/grid.py — shared by the modules
  ds/                   discord.py bot + service.py (needs_restart=True)
  webhooks/             FastAPI app: main.py mounts the modules' routers, routes/telegram.py, /health
```

- **An update is Telegram's only with the secret** (`routes/telegram.py:webhook_secret`, made from the bot's token, set in
  `set_webhook`): `from_user` proves nothing without it. The handlers' admin checks stand on that.
- **Telegram webhook answers at once**, the update is handled in a background task. Telegram does not
  send the next update until this one is answered — a long handler froze the whole bot. Locally
  (`DEBUG=True`) it is polling; behaviour that differs between the two is a bug.
- **app.state**: `bot`/`dp` set via `webhooks/setup.py`; the GitHub service is found through `ServiceManager` (`modules/github/webhook.py` → `receive`).
- **Discord toggle** requires a bot restart (`needs_restart = True`).
- `modules/jobs/api.py`, `modules/site_contact/api.py`, `modules/analytics/api.py`, `modules/notify/api.py` (the Claude harness) and `modules/watch/api.py` (the watch) serve contracts others call — `../docs/contracts.md`.
