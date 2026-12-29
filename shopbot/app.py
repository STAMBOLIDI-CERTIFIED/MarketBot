from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    TelegramObject,
    Update,
)

from .config import Settings
from .db import Database
from .handlers import BotHandlers
from .logging_setup import setup_logging
from .renderer import Renderer
from .repository import Repository
from .services import ShopService

logger = logging.getLogger(__name__)


class DedupeMiddleware(BaseMiddleware):
    """Skips a Telegram update that was already fully processed.

    The update is marked only after the handler returns, so a failed
    update can be retried by Telegram instead of being lost.
    """

    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update_id = getattr(event, "update_id", None)
        if update_id and self.repo.is_update_processed(update_id):
            logger.debug("skipping duplicate update %s", update_id)
            return None
        result = await handler(event, data)
        if update_id:
            self.repo.mark_update_processed(update_id)
        return result


def create_dispatcher(
    settings: Settings,
    repo: Repository,
    service: ShopService,
    renderer: Renderer,
) -> tuple[Dispatcher, BotHandlers]:
    dp = Dispatcher()
    handlers = BotHandlers(settings, repo, service, renderer)
    dp.update.outer_middleware(DedupeMiddleware(repo))
    dp.include_router(handlers.router)
    return dp, handlers


async def set_commands(bot: Bot, owner_id: int = 0) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Меню магазина"),
            BotCommand(command="menu", description="Каталог"),
            BotCommand(command="help", description="Помощь"),
            BotCommand(command="cancel", description="Отменить действие"),
            BotCommand(command="id", description="Показать ID чата"),
        ],
        scope=BotCommandScopeDefault(),
    )
    if not owner_id:
        return
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Заказы и админка"),
                BotCommand(command="admin", description="Админка"),
                BotCommand(command="menu", description="Заказы и админка"),
                BotCommand(command="help", description="Помощь"),
                BotCommand(command="cancel", description="Отменить действие"),
                BotCommand(command="id", description="Показать ID чата"),
            ],
            scope=BotCommandScopeChat(chat_id=owner_id),
        )
    except TelegramBadRequest as exc:
        logger.warning("cannot set owner commands for chat %s: %s", owner_id, exc)


async def check_channel_access(bot: Bot, settings: Settings) -> None:
    if not settings.channel_id:
        logger.warning(
            "CHANNEL_ID is empty: the bot will not receive channel direct messages "
            "updates and cannot check its admin rights"
        )
        return
    try:
        chat = await bot.get_chat(settings.channel_id)
    except Exception as exc:
        logger.warning("cannot read channel %s: %s", settings.channel_id, exc)
        return
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(settings.channel_id, me.id)
    except Exception as exc:
        logger.warning(
            "cannot check bot rights in channel %s: %s",
            settings.channel_id,
            exc,
        )
        return
    if not getattr(member, "can_manage_direct_messages", False):
        logger.warning(
            "bot lacks the 'Manage Direct Messages' admin right in channel %s",
            settings.channel_id,
        )


async def main() -> None:
    settings = Settings.load()
    settings.require_runtime()
    setup_logging(settings.log_level)

    db = Database(settings.db_path, database_url=settings.database_url)
    db.initialize()
    repo = Repository(db)
    if settings.seed_demo:
        seeded = repo.seed_demo()
        if seeded:
            logger.info("seeded %s demo products", seeded)
    service = ShopService(repo, settings)

    bot = Bot(
        settings.bot_token,
        default=DefaultBotProperties(link_preview_is_disabled=True),
    )
    try:
        me = await bot.get_me()
        if not settings.bot_username:
            settings.bot_username = me.username or ""
        logger.info("bot @%s is starting", me.username)
        await set_commands(bot, settings.owner_id)
        await check_channel_access(bot, settings)

        renderer = Renderer(bot, settings)
        dp, handlers = create_dispatcher(settings, repo, service, renderer)
        expiry_task = asyncio.create_task(handlers.expiry_loop())
        report_task = asyncio.create_task(handlers.daily_report_loop())
        try:
            await dp.start_polling(
                bot,
                allowed_updates=dp.resolve_used_update_types(),
            )
        finally:
            for task in (expiry_task, report_task):
                task.cancel()
            for task in (expiry_task, report_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
    finally:
        await bot.session.close()
        db.close()
        logger.info("bot stopped")


def run() -> None:
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        raise SystemExit(f"Ошибка запуска: {exc}") from None
