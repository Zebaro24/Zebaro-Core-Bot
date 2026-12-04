from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.version import project_version


class Settings(BaseSettings):
    app_name: str = "Zebaro-Core-Bot"
    description: str = ""
    author: str = "Zebaro (zebaro.dev)"
    version: str = project_version()

    debug: bool = False

    # Читается из стандартной переменной TZ: в Docker она же задаёт время в логах,
    # а здесь — часовой пояс cron-задач шедулера (иначе в контейнере это UTC).
    tz: str = "Europe/Berlin"

    services_state_file: str = "services.json"

    telegram_admin_id: int
    telegram_docker_access_ids: list[int] | str

    telegram_bot_token: str
    discord_bot_token: str
    # The GitHub App "Zebaro Core Bot" (modules/github): its id, its private key as base64 of the PEM
    # (one line, as the deploy's env file needs), the webhook secret. Empty — the service stays idle.
    gh_app_id: int = 0
    gh_app_key: str = ""
    gh_webhook_secret: str = ""
    # The only account whose events are taken (the App is private, this holds even if it is not), and whose
    # own issues and PRs are not "someone else's".
    gh_owner: str = "Zebaro24"

    webhook_url: str

    # Jobs API (/jobs/*, the MCP's jobs_* tools); empty = the endpoints refuse everything.
    jobs_api_token: str = ""
    # An application with no event for this many days is turned down as "no_response" (daily, 10:00).
    no_response_days: int = 21

    # Shared secret with zebaro.dev's contact form; empty = the endpoint refuses everything.
    site_contact_token: str = ""

    # Claude's notifications from the owner's PC (/notify, docs/contracts/notify.md); empty = refused.
    notify_api_token: str = ""

    # The owner's watch (/watch/*, docs/contracts/watch-api.md); empty = refused.
    watch_api_token: str = ""

    # Tuya cloud project linked to the owner's Smart Life account (iot.tuya.com → Cloud → project →
    # Access ID / Secret; its data center's URL). Empty — /watch/lights answers 503.
    tuya_client_id: str = ""
    tuya_secret: str = ""
    tuya_base_url: str = "https://openapi.tuyaeu.com"

    # wg-easy (the VPN server) API: host network, web UI bound to the Docker bridge.
    wg_easy_url: str = "http://host.docker.internal:51821"
    wg_easy_username: str = "zebaro"
    wg_easy_password: str = ""
    # The owner's PC over the VPN, for Work.ua / Robota.ua / LinkedIn: http://user:pass@10.0.0.2:8899
    # (modules/jobs/collect/home.py). Empty — those boards go straight from the server.
    home_proxy_url: str = ""
    # 7zSD.sfx and the WireGuard MSIs the Windows installer is built from (baked into the image).
    vpn_installer_dir: str = "/opt/vpn-installer"

    # SQL through SQLAlchemy (app/core/sql.py): PostgreSQL in compose (zebaro-core-pg), SQLite by default.
    database_url: str = "sqlite+aiosqlite:///zebaro.db"

    # Monobank personal API (the Spotify family jar). Empty token — the service stays idle.
    monobank_token: str = ""
    # Path secret of /webhook/monobank/<secret>: Monobank's personal webhooks are not signed.
    monobank_webhook_secret: str = ""
    # First start: the jar and the card to use and the plan's first charge (YYYY-MM-DD). With all
    # three the bot sets itself up and loads the whole history; empty — set up in /spotify.
    monobank_jar_id: str = ""
    monobank_card_id: str = ""
    spotify_since: str = ""

    playwright_ws_endpoint: str = "ws://localhost:9222"

    playwright_container_name: str = "zebaro-core-playwright"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @field_validator("telegram_docker_access_ids", mode="before")
    def split_admin_ids(cls, v):
        if isinstance(v, str):
            return [int(i) for i in v.split(",") if i]
        return v

    @model_validator(mode="after")
    def check_all_not_none(cls, model):
        values = model.model_dump()
        missing = [k for k, v in values.items() if v is None]
        if missing:
            raise ValueError(f"The following settings are not set: {', '.join(missing)}")
        return model


settings = Settings()  # type: ignore
