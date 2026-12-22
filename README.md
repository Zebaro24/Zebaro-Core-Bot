# Zebaro-Core-Bot

[![Project Status](https://img.shields.io/badge/Status-Development-yellow)]()
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.135-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Aiogram](https://img.shields.io/badge/Aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![discord.py](https://img.shields.io/badge/discord.py-2.x-5865F2?logo=discord&logoColor=white)](https://discordpy.readthedocs.io/)
[![Playwright](https://img.shields.io/badge/Playwright-1.63-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![License](https://img.shields.io/badge/License-MIT-green)](./LICENSE)

Multi-platform automation bot: Telegram, Discord, FastAPI webhooks, Docker control, GitHub alerts, job scraping.

> ⚠️ The project is currently under active development.

---

## Features

**Telegram Bot (Aiogram 3)**
- Admin utilities: chat ID, server health
- Docker control: `/server_status` — projects and containers as tables, two-column paged buttons, start/stop/restart, logs
- VPN: `/vpn` — WireGuard (wg-easy) clients with online status and traffic; add with a chosen address (`10.0.0.<n>`), enable/disable, access expiry, rename, readdress, delete; sends two named profiles (full / LAN) or a one-file Windows installer
- Spotify Family: `/spotify` — the family plan paid from a Monobank jar: who paid, who owes, "paid until", corrections by hand, stats; members join by an invite link and get their own `/spotify`
- Service manager: enable/disable services and infrastructure at runtime via `/services`
- GitHub: `/github` — which repos, how loud (all / failures / off), which forum topic; `/bind` inside a topic
- Job notifications: scheduled digests from multiple sources, stats on demand via `/job_stats`

**Discord Bot (discord.py)**
- Commands and events with activity presence
- Can be toggled on/off at runtime (requires bot restart)

**Webhooks API (FastAPI + Uvicorn)**
- GitHub through one App for every repo of the account: a quiet log in forum topics (one message per commit
  and per release, edited as CI/CD runs), failures and outside issues/PRs loud in the owner's chat with
  buttons; repos, levels and topics chosen in `/github`
- Telegram webhook mode for production
- Routes under `/webhook/github` and `/webhook/telegram`; public `/jobs/r/<id>` (click-tracked vacancy links) and `/health`
- Jobs API under `/jobs/*` for the MCP's `jobs_*` tools: vacancy list with whole-word filters and cursor paging, one vacancy in full, the funnel (by source, stack, search, week), the weekly digest's numbers. Contract: [`docs/contracts/jobs-api.md`](docs/contracts/jobs-api.md)
- `POST /site/contact` — zebaro.dev's contact form → a Telegram message with a reply button; bearer token, compose network only (404 through the public tunnel), 5 messages an hour per sender
- `POST /analytics/event` — visits and events of the owner's sites, passed on by zebaro.dev's server: no cookies, the IP only as a hash whose salt changes daily, bots dropped, kept 24 months; bearer token, compose network only. Contract: [`docs/contracts/analytics.md`](docs/contracts/analytics.md)
- Telegram updates are answered at once and handled in the background

**Job Search & Scraping**
- Headless browsing via Playwright Stealth (remote browser server, full Chromium in new headless mode)
- Searches every hour, 9:00–21:00 local time
- Sources: DOU, Djinni, LinkedIn (guest search, no login), Robota.ua, Work.ua, NoFluffJobs (HappyMonday, BazaIT, Wellfound and Jooble listeners are kept but switched off); Djinni's card fields (work format, countries, years, English, salary, applicants) are read as they are
- Work.ua, Robota.ua and LinkedIn block the server's datacenter IP; with `HOME_PROXY_URL` they go through the owner's PC over the VPN — `python scripts/home_proxy.py` there (stdlib only: CONNECT :443, only the server's address, only with the login). A PC that is off is a line in the day's message, not a message of its own; LinkedIn's window then reaches back to its last full pass (one day to a week, up to 5 pages a search)
- An early startup (founding / seed / stealth in the title or text) is never above the 👀 tier, with a warning — the target is companies of ~50 people and more; a stored id older than 60 days that was never answered no longer hides a live repost
- Python is required: frontend, JS/TS full-stack and Node positions without it are filtered out (AI titles stay, marked: a developer / engineer of junior–middle level or up to 2 years as 🔥, the rest as 👀)
- Three tiers (on target / your stack / partial) with warnings (no Python in an AI vacancy is a ⛔ line of its own), apply / mismatch / not-interested buttons with reasons; the partial tier arrives as one summary message with "open" buttons
- The day's message opens with the search figures, refreshed every run and there from 10:00 even with no partial match: the run count, distinct cards seen (a card every run sees counts once), new, filtered out and why, sent; a board that showed no card (broken), pages that failed, boards skipped for the home PC. Counted per run in kv `job_day:<date>` (`modules/jobs/collect/runs.py`)
- The description highlights the stack and the red flags (another stack, 4+ years, senior, English above B1, office)
- Cross-site duplicate marks, the company's history (other vacancies answered or opened there, 180 days), muting a company, outcomes after applying (reply / interview / offer / rejection), a weekly digest on Fridays: a message of the week's results (applications, answers, the last four weeks) and what to do (interviews going on, whom to remind, undecided 🔥, dead searches, the filter's misses, the CV to rework, up to 10 topics to learn — asked for and missing from the CVs), and a second one of the market in tables (roles, experience, English, format, the technologies required and whether the CV has them, salary, competition)

**VPN (WireGuard via wg-easy)**
- `zebaro-core-vpn` runs wg-easy in the host network: `10.0.0.1` is the server itself (Samba, the home PC at `10.0.0.2`)
- Addresses: `.2–.9` the owner's devices, `.10–.99` chosen per person, `.100+` automatic; DNS is AdGuard (ads blocked)
- The Windows installer is a 7-Zip SFX: installs WireGuard 1.1.1 only when missing or older, imports `Zebaro-<Name>` and `Zebaro-<Name>-LAN`, switches one on unless another VPN is active
- Traffic history survives counter resets (SQL); first-connection and access-expiry notices; weekly table on Fridays

**Spotify Family (Monobank)**
- The jar's top-ups (`Від: <name>`) and the Spotify charges on the card come in by Monobank's webhook (`/webhook/monobank/<secret>`) and a daily statement poll (09:40, before the reminders; «Обновить» polls on demand); the whole history loads from a chosen date
- Each charge is split equally among the members active that day (kopecks left over go to the owner); balances are recomputed from the full history, so a corrected join date fixes every number
- Unknown senders are asked about once: a member's other name, a new member, or not counted
- Three days and one day before the charge: members short of their share get a reminder with a top-up link, the owner gets the jar and the card balance ("withdraw X from the jar" / "short of X"); after the charge — debtors at once and three days later; a price change in dollars is flagged
- Stored in SQL (SQLAlchemy + Alembic), like everything the bot keeps

**Infrastructure management**
- The Playwright container started/stopped on demand
- Cascade logic: disabling infrastructure disables dependent services
- State persisted across restarts in `services.json`

---

## Tech Stack

| Layer | Technology |
|---|---|
| Bots | Aiogram 3 (Telegram), discord.py 2 |
| Web | FastAPI + Uvicorn |
| Scraping | Playwright + playwright-stealth + BeautifulSoup4 |
| Scheduler | APScheduler |
| Docker | docker SDK for Python |
| Database | PostgreSQL 17 (SQLAlchemy 2 + asyncpg, Alembic); SQLite in the tests |
| Config | pydantic-settings |
| Tooling | Poetry, ruff (format + lint + security rules), mypy, pip-audit — all through `scripts/gate.py` |
| Testing | pytest, pytest-asyncio, pytest-cov |

---

## Installation & Setup

**1. Clone**
```bash
git clone https://github.com/Zebaro24/Zebaro-Core-Bot.git
cd Zebaro-Core-Bot
```

**2. Install dependencies**
```bash
poetry install
```

**3. Create `.env`**
```bash
cp .env.example .env   # names of every variable; fill in the values
```

`TELEGRAM_DOCKER_ACCESS_IDS` — comma-separated Telegram user IDs allowed to manage Docker.

---

## Quick Start (Docker Compose)

```bash
docker compose up -d
```

Starts four containers:
- `zebaro-core-pg` — PostgreSQL 17 with pgvector: role and database `zebaro_core`; needs `POSTGRES_PASSWORD`
- `zebaro-core-playwright` — Playwright browser server
- `zebaro-core-bot` — bot + webhooks on `127.0.0.1:8000` (port configurable via `APP_PORT`; the
  Cloudflare Tunnel is the only way in)
- `zebaro-core-vpn` — wg-easy (WireGuard, UDP 51820; API on the Docker bridge only); needs `WG_PASSWORD`

---

## Running Locally

```bat
scripts\dev.bat infra   :: PostgreSQL + Playwright in Docker (needs docker-compose.override.yml for ports)
scripts\dev.bat         :: the bot: poetry run python -m app.main
```

With `DEBUG=True` the Telegram bot uses polling; the webhooks API is on `http://127.0.0.1:8000`.

---

## Quality Gate

One command runs every check — the same one CI runs and CD runs before deploying:

```bash
python scripts/gate.py            # poetry-lock, ruff format, ruff check, mypy, pip-audit, pytest
python scripts/gate.py --lint     # fast: lint and types only
python scripts/gate.py --strict   # tests with coverage
python scripts/gate.py --fix      # apply ruff's fixes and formatting first
```

See `scripts/README.md` for the release and production helpers.

---

## Configuration Reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | yes | — | Telegram Bot API token |
| `TELEGRAM_ADMIN_ID` | yes | — | Telegram user ID for admin commands |
| `TELEGRAM_DOCKER_ACCESS_IDS` | yes | — | Comma-separated IDs for Docker control |
| `DISCORD_BOT_TOKEN` | yes | — | Discord bot token |
| `GH_APP_ID` | yes (prod) | `0` (GitHub idle) | The GitHub App "Zebaro Core Bot" — its id |
| `GH_APP_KEY` | yes (prod) | empty | The App's private key: base64 of the PEM, one line |
| `GH_WEBHOOK_SECRET` | yes (prod) | empty (webhook refuses) | The App's webhook HMAC secret |
| `WEBHOOK_URL` | yes | — | Public base URL for webhooks and vacancy links |
| `JOBS_API_TOKEN` | no | empty (endpoints refuse) | Bearer token for the Jobs API (`/jobs/*` except `/jobs/r/<id>`), the MCP's client |
| `SITE_CONTACT_TOKEN` | no | empty (endpoint refuses) | Shared with zebaro.dev (`CONTACT_TOKEN` there) for `/site/contact` |
| `SITE_ANALYTICS_TOKEN` | no | empty (endpoint refuses) | Shared with zebaro.dev (`ANALYTICS_TOKEN` there) for `/analytics/*` |
| `NOTIFY_API_TOKEN` | no | empty (endpoint refuses) | Bearer token for `/notify` — Claude's notifications from the owner's PC (`docs/contracts/notify.md`) |
| `WATCH_API_TOKEN` | no | empty (endpoints refuse) | Bearer token for `/watch/*` — the owner's watch, through Zepp on the phone (`docs/contracts/watch-api.md`) |
| `POSTGRES_PASSWORD` | yes for compose | — | Role `zebaro_core` of `zebaro-core-pg`; set once — read on the first start only, URL-safe |
| `WG_PASSWORD` | yes for compose | — | wg-easy admin password (12+ chars); the bot gets it as `WG_EASY_PASSWORD` |
| `HOME_PROXY_URL` | no | empty (boards go direct) | `http://user:pass@10.0.0.2:8899` — HTTP proxy on the owner's PC in the VPN; Work.ua, Robota.ua and LinkedIn are opened through it (they block the server's IP) and skipped in 2 s when it is off |
| `WG_HOST` | no | `server.zebaro.dev` | Endpoint clients connect to; must resolve straight to the server (no Cloudflare proxy) |
| `MONOBANK_TOKEN` | no | empty (Spotify idle) | Monobank personal API token (api.monobank.ua) |
| `MONOBANK_WEBHOOK_SECRET` | no | empty (no webhook, poll only) | Path secret of `/webhook/monobank/<secret>` — personal webhooks are not signed |
| `MONOBANK_JAR_ID`, `MONOBANK_CARD_ID`, `SPOTIFY_SINCE` | no | empty (set up in `/spotify`) | With all three the first start sets itself up: the jar and the card, the whole history since that date (`YYYY-MM-DD`), the jar's senders as members |
| `DATABASE_URL` | no | `sqlite+aiosqlite:///zebaro.db` | SQL database; compose: `postgresql+asyncpg://zebaro_core:…@zebaro-core-pg:5432/zebaro_core` |
| `TZ` | no | `Europe/Berlin` | Scheduler timezone (and log time in Docker) |
| `SERVICES_STATE_FILE` | no | `services.json` | Where `/services` toggles are saved |
| `PLAYWRIGHT_WS_ENDPOINT` | no | `ws://localhost:9222` | Playwright browser WebSocket URL |
| `DEBUG` | no | `false` | Polling mode when `true`, webhook mode when `false` |

---

## Contact

- Developer: Denys Shcherbatyi
- Email: zebaro.work@gmail.com

## License

MIT — see [LICENSE](./LICENSE).
