"""Entry point: python -m app.main"""

import asyncio
import hashlib
import logging
import sys
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.webhook.aiohttp_server import SimpleRequestHandler
from aiohttp import web
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
from alembic import command
from alembic.config import Config

from app.bot.setup import build_dispatcher
from app.config import Settings, get_settings
from app.database.fsm_storage import DbStorage
from app.database.session import create_engine, create_sessionmaker
from app.integrations.dia_n_website import DiaNWebsiteSource
from app.services.notification_service import NotificationService
from app.services.sync_service import SyncService

logger = logging.getLogger("app")
ROOT = Path(__file__).resolve().parent.parent


class _RedactSecrets(logging.Filter):
    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if any(s in message for s in self.secrets):
            for s in self.secrets:
                message = message.replace(s, "***")
            record.msg, record.args = message, None
        return True


def setup_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactSecrets([settings.bot_token.get_secret_value()]))
    logging.basicConfig(level=settings.log_level.upper(), handlers=[handler], force=True)
    for noisy in ("httpx", "httpcore", "aiogram.event", "aiohttp.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def run_migrations(database_url: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["database_url"] = database_url
    command.upgrade(cfg, "head")


async def set_commands(bot: Bot, settings: Settings) -> None:
    await bot.set_my_commands([BotCommand(command="start", description="Головне меню")], BotCommandScopeDefault())
    if settings.owner_telegram_id:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Головне меню"),
                BotCommand(command="admin", description="Меню власника"),
            ],
            BotCommandScopeChat(chat_id=settings.owner_telegram_id),
        )


def webhook_secret(settings: Settings) -> str:
    """Secret derived from the bot token: used in the webhook path and checked in Telegram's header."""
    return hashlib.sha256(settings.bot_token.get_secret_value().encode()).hexdigest()[:32]


def build_webhook_app(bot: Bot, dp: Dispatcher, settings: Settings) -> tuple[web.Application, str]:
    secret = webhook_secret(settings)
    path = f"/webhook/{secret}"
    app = web.Application()

    async def health(_: web.Request) -> web.Response:  # for Render health checks / uptime pings
        return web.Response(text="OK")

    app.router.add_get("/", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=path)
    return app, path


async def run_webhook(bot: Bot, dp: Dispatcher, settings: Settings) -> None:
    secret = webhook_secret(settings)
    app, path = build_webhook_app(bot, dp, settings)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", settings.port).start()
    await bot.set_webhook(
        settings.webhook_base_url.rstrip("/") + path,
        secret_token=secret,
        allowed_updates=dp.resolve_used_update_types(),
    )
    logger.info("Webhook mode: listening on port %s", settings.port)
    await dp.emit_startup(bot=bot)
    try:
        await asyncio.Event().wait()  # run until the process is stopped
    finally:
        await dp.emit_shutdown(bot=bot)
        await runner.cleanup()


async def run_bot(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    sessionmaker = create_sessionmaker(engine)
    bot = Bot(settings.bot_token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    source = DiaNWebsiteSource(settings.website_url, timeout=settings.http_timeout_seconds)
    notifier = NotificationService(bot, settings.owner_telegram_id)
    sync_service = SyncService(source, sessionmaker, notifier, settings.sync_interval_minutes)
    dp = build_dispatcher(settings, sessionmaker, sync_service, notifier, DbStorage(sessionmaker))

    if not settings.owner_telegram_id:
        logger.warning("OWNER_TELEGRAM_ID is not set: admin panel disabled. Send /myid to the bot to get your ID.")
    try:
        await set_commands(bot, settings)
    except Exception as exc:  # noqa: BLE001 - not critical
        logger.warning("Could not set bot commands: %s", exc)

    sync_task = asyncio.create_task(sync_service.run_forever(), name="catalog-sync")
    try:
        logger.info("Bot started")
        if settings.webhook_base_url:
            await run_webhook(bot, dp, settings)
        else:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        sync_task.cancel()
        await asyncio.gather(sync_task, return_exceptions=True)
        await source.aclose()
        await bot.session.close()
        await engine.dispose()
        logger.info("Bot stopped")


def main() -> None:
    settings = get_settings()
    setup_logging(settings)
    run_migrations(settings.database_url)
    asyncio.run(run_bot(settings))


if __name__ == "__main__":
    main()
