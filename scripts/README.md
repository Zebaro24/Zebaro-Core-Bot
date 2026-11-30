# `scripts/` — Zebaro-Core-Bot tooling

Plain standard-library Python and dependency-free `.bat`: the tooling has to work before
`poetry install` ever ran. Run it **from the repo root** (the bat files find the root themselves).

| Script             | What it does                                                                                                                                  |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `gate.py`          | **The only checker.** poetry-lock, ruff format, ruff check, mypy, deploy lint, pip-audit, pytest — exactly what CI runs before a deploy. Never call the checkers by hand |
| `release.py`       | Cuts a release: version in `pyproject.toml` → `CHANGELOG` → commit → tag. **Does not push**; the approval comes from the workspace's `scripts/approve.py` |
| `deploy.py`        | The project's half of the shared CD (template-managed): lints `docker-compose.yml` against the deploy standard, bundles what the server runs |
| `dev.bat`          | Locally: `dev` (the bot), `dev infra` / `dev stop` (PostgreSQL + Playwright in Docker), `dev gate`, `dev install`                              |
| `prod.bat`         | Production over SSH: `prod health`, `prod ps`, `prod logs [c] [since]`, `prod state`, `prod restart <c>`, `prod` (a shell)                    |
| `home_proxy.py`    | Runs on the owner's PC: the proxy the job search reaches some boards through, over the VPN (`app/modules/jobs/collect/home.py`)              |
| `migrate_to_pg.py` | One-off move of MongoDB + SQLite → PostgreSQL with every value compared. Needs `poetry install` (the exception to the rule above); leaves with MongoDB |

## Cheat sheet

```bash
python scripts/gate.py                     # everything, exactly as CI
python scripts/gate.py --lint              # lint and types, no tests — fast, while working
python scripts/gate.py --tests             # tests only
python scripts/gate.py --strict            # + coverage (before a release; CI runs this)
python scripts/gate.py --fix               # ruff check --fix + ruff format first, then the gate
python scripts/gate.py --only pytest -- tests/interfaces/test_telegram_webhook.py
python scripts/gate.py --list              # which checks exist

python scripts/release.py --bump minor --dry-run
```

```bat
scripts\dev.bat infra                      :: PostgreSQL + Playwright
scripts\dev.bat                            :: the bot locally (polling, from .env)
scripts\prod.bat health                    :: is production alive
scripts\prod.bat logs                      :: the bot's logs for the last day
scripts\prod.bat logs zebaro-core-playwright 1h
```

## Production

Compose in `/srv/zebaro-core/zebaro-core-bot` (compose project `zebaro-core`, shared with the MCP and
the site), data in `/srv/zebaro-core/data`, public address `https://bot.zebaro.dev`. The SSH target
comes from the user variables `PROD_USER` / `PROD_HOST` (set once with `setx`); `PROD_URL` overrides
the public address.

**Logging into the server is an outward action** — ask before the first `ssh` in a task.
`prod health` goes over public HTTP and never logs in — use it freely.

Process, gate and conventions: the workspace's `/playbook`.
