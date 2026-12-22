import logging

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app.core.config import settings
from app.interfaces.webhooks.routes.endpoints import router
from app.modules.analytics.api import router as analytics_router
from app.modules.jobs.api import PREFIX as JOBS_PREFIX
from app.modules.jobs.api import ApiError, api_error_handler, validation_error_handler
from app.modules.jobs.api import public_router as jobs_public_router
from app.modules.jobs.api import router as jobs_router
from app.modules.login.api import router as login_router
from app.modules.notify.api import router as notify_router
from app.modules.site_contact.api import router as site_router
from app.modules.watch.api import router as watch_router

logger = logging.getLogger("webhooks.main")

app = FastAPI(
    title=settings.app_name,
    description=settings.description,
    version=settings.version,
    debug=settings.debug,
)

# Route handlers access shared objects (bot, dp) via app.state.
# These are injected by setup_telegram_webhook() before the first request arrives.
app.state.bot = None
app.state.dp = None

app.include_router(router, prefix="/webhook", tags=["webhook"])
# Not under /webhook: the vacancy buttons already sent to Telegram link to {webhook_url}/jobs/r/<id>.
app.include_router(jobs_public_router, prefix=JOBS_PREFIX, tags=["jobs"])
# The Jobs API for the MCP (docs/contracts/jobs-api.md); its own error format.
app.include_router(jobs_router, prefix=JOBS_PREFIX, tags=["jobs"])
app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
# zebaro.dev's contact form, from the site container inside the compose network only.
app.include_router(site_router, prefix="/site", tags=["site"])
# Visits and events of the owner's sites, from the site container too (docs/contracts/analytics.md).
app.include_router(analytics_router, prefix="/analytics", tags=["analytics"])
# The owner's sign-in to zebaro.dev (docs/contracts/login.md), from the site container only.
app.include_router(login_router, prefix="/login", tags=["login"])
# Claude's notifications from the owner's PC (docs/contracts/notify.md): public, Bearer only.
app.include_router(notify_router, prefix="/notify", tags=["notify"])
# The owner's watch, through Zepp on the phone (docs/contracts/watch-api.md): public, Bearer only.
app.include_router(watch_router, prefix="/watch", tags=["watch"])


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    """Liveness for `scripts/prod.bat health` and post-deploy checks: the web server answers."""
    return {"status": "ok", "version": settings.version}


async def start_webhooks() -> None:
    logger.info("Starting webhook server on :8000")
    config = uvicorn.Config(app, host="0.0.0.0", log_config=None)  # the container's port
    server = uvicorn.Server(config)
    await server.serve()
