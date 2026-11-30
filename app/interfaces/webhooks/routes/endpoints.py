from fastapi import APIRouter

from app.interfaces.webhooks.routes.telegram import router as telegram_router
from app.modules.github.webhook import router as github_router
from app.modules.spotify.webhook import router as monobank_router

router = APIRouter()

router.include_router(github_router, prefix="/github")
router.include_router(telegram_router, prefix="/telegram")
router.include_router(monobank_router, prefix="/monobank")
