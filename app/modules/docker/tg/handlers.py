import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import InputRichMessage, Message

from app.modules.docker.manager import DockerManager
from app.modules.docker.tg.formatters import format_manager_rich
from app.modules.docker.tg.keyboards import get_docker_manager_kb
from app.modules.docker.tg.middleware import docker_middleware

logger = logging.getLogger("tg.handlers.admin.server_status")

router = Router()
router.message.middleware(docker_middleware)


@router.message(Command("server_status"))
async def server_status_command(message: Message, docker_manager: DockerManager) -> None:
    logger.info("Server status requested by user_id=%s", message.from_user.id if message.from_user else "unknown")
    if message.bot:
        await message.bot.send_chat_action(message.chat.id, "typing")

    docker_manager.update_projects()
    docker_manager.update_stats()

    await message.answer_rich(
        rich_message=InputRichMessage(html=format_manager_rich(docker_manager)),
        reply_markup=get_docker_manager_kb(docker_manager),
    )
