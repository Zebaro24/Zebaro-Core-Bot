---
paths:
  - 'app/core/**'
  - 'app/modules/**/store.py'
  - 'app/modules/**/models.py'
  - 'app/modules/vpn/**'
  - 'migrations/**'
  - 'docker-compose.yml'
  - 'Dockerfile'
---

# Storage and infrastructure

The module map and the layering: `modules.md`.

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
