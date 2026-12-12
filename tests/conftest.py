"""Test harness: a Bot whose HTTP session records requests instead of calling Telegram,
an in-memory SQLite database and a fake catalog source. No network access."""

import itertools
from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.methods import TelegramMethod
from aiogram.types import CallbackQuery, Chat, Contact, Message, MessageId, PhotoSize, Update, User
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.pool import StaticPool

from app.bot.setup import build_dispatcher
from app.config import Settings
from app.database.fsm_storage import DbStorage
from app.database.models import Base
from app.database.session import create_engine, create_sessionmaker
from app.integrations.base import CatalogSourceError, ExternalCategory, ExternalProduct
from app.services.notification_service import NotificationService
from app.services.sync_service import SyncService

OWNER_ID = 111
CLIENT_ID = 222
STRANGER_ID = 333
TOKEN = "42:TEST-TOKEN-not-real"


class MockedSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod] = []
        self._ids = itertools.count(1000)
        self.fail_for_chat: set[int] = set()

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout: int | None = None) -> Any:
        from aiogram.exceptions import TelegramForbiddenError

        self.requests.append(method)
        name = type(method).__name__
        chat_id = getattr(method, "chat_id", None)
        if chat_id in self.fail_for_chat and name in ("SendMessage", "SendPhoto"):
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked by the user")
        if name == "CopyMessage":
            return MessageId(message_id=next(self._ids))
        if name in ("SendMessage", "SendPhoto") or name.startswith("EditMessage"):
            photo = [PhotoSize(file_id="file-id", file_unique_id="u", width=1, height=1)] if "Photo" in name or "Media" in name else None
            return Message(
                message_id=getattr(method, "message_id", None) or next(self._ids),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id or 0, type="private"),
                text=getattr(method, "text", None) if not photo else None,
                caption=getattr(method, "caption", None),
                photo=photo,
            ).as_(bot)
        return True

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""

    # --- helpers for assertions ---
    def sent(self, chat_id: int | None = None) -> list[str]:
        """Texts/captions of all messages sent or edited (optionally for one chat)."""
        out = []
        for m in self.requests:
            if type(m).__name__ == "AnswerCallbackQuery":
                continue
            if chat_id is not None and getattr(m, "chat_id", None) != chat_id:
                continue
            text = getattr(m, "text", None) or getattr(m, "caption", None)
            media = getattr(m, "media", None)
            if media is not None and getattr(media, "caption", None):
                text = media.caption
            if text:
                out.append(text)
        return out

    def alerts(self) -> list[str]:
        return [m.text for m in self.requests if type(m).__name__ == "AnswerCallbackQuery" and m.text]

    def clear(self) -> None:
        self.requests.clear()


def ext_product(external_id: int, name: str, price: int | None, stock: str = "instock", cat: int = 20, **kw) -> ExternalProduct:
    return ExternalProduct(
        external_id=external_id,
        name=name,
        slug=f"p{external_id}",
        permalink=f"https://example.test/p{external_id}/",
        short_description="Короткий опис",
        description="Повний опис",
        specs=[("Потужність", "600 Вт")],
        price=price,
        images=kw.get("images", [f"https://example.test/{external_id}-1.webp", f"https://example.test/{external_id}-2.webp"]),
        sku=f"sku-{external_id}",
        stock_status=stock,
        is_purchasable=kw.get("is_purchasable", True),
        category_external_ids=[cat],
    )


class FakeSource:
    """In-memory CatalogSource used by tests (test data only)."""

    def __init__(self) -> None:
        self.categories = [
            ExternalCategory(20, "Стабілізатори напруги", "voltage-stabilizers", None),
            ExternalCategory(25, "Сонячні контролери", "solar-controllers", None),
        ]
        self.products = [
            ext_product(1, "Тестовий стабілізатор А", 417000),
            ext_product(2, "Тестовий стабілізатор Б", 328000, stock="outofstock"),
            ext_product(3, "Тестовий контролер", 1100000, cat=25),
        ]
        self.fail = False
        self.calls = 0

    def _check(self) -> None:
        self.calls += 1
        if self.fail:
            raise CatalogSourceError("Сайт недоступний (тест)")

    async def fetch_categories(self):
        self._check()
        return list(self.categories)

    async def fetch_products(self):
        self._check()
        return list(self.products)

    async def fetch_products_by_ids(self, ids):
        self._check()
        return [p for p in self.products if p.external_id in ids]

    async def aclose(self):
        pass

    def set_price(self, external_id: int, price: int) -> None:
        from dataclasses import replace

        self.products = [replace(p, price=price) if p.external_id == external_id else p for p in self.products]


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        bot_token=TOKEN,
        owner_telegram_id=OWNER_ID,
        database_url="sqlite+aiosqlite:///:memory:",
    )


@pytest.fixture
async def sessionmaker():
    engine = create_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_sessionmaker(engine)
    await engine.dispose()


@pytest.fixture
async def session(sessionmaker: async_sessionmaker[AsyncSession]):
    async with sessionmaker() as s:
        yield s


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def bot() -> Bot:
    return Bot(TOKEN, session=MockedSession(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))


@pytest.fixture
def tg(bot: Bot) -> MockedSession:
    return bot.session  # type: ignore[return-value]


@pytest.fixture
def notifier(bot: Bot, settings: Settings) -> NotificationService:
    return NotificationService(bot, settings.owner_telegram_id)


@pytest.fixture
async def sync_service(source, sessionmaker, notifier, settings) -> SyncService:
    service = SyncService(source, sessionmaker, notifier, settings.sync_interval_minutes)
    return service


@pytest.fixture
async def synced(sync_service: SyncService, tg: MockedSession) -> SyncService:
    result = await sync_service.sync()
    assert result.ok
    tg.clear()
    return sync_service


@pytest.fixture
def dp(settings, sessionmaker, sync_service, notifier) -> Dispatcher:
    return build_dispatcher(settings, sessionmaker, sync_service, notifier, DbStorage(sessionmaker))


class Client:
    """Simulates a Telegram user talking to the bot."""

    _update_ids = itertools.count(1)
    _message_ids = itertools.count(1)

    def __init__(self, dp: Dispatcher, bot: Bot, user_id: int, name: str = "Тест Клієнт") -> None:
        self.dp, self.bot = dp, bot
        self.user = User(id=user_id, is_bot=False, first_name=name.split()[0], last_name=name.split()[-1], username=f"user{user_id}")
        self.chat = Chat(id=user_id, type="private")

    def _message(self, **kw) -> Message:
        return Message(message_id=next(self._message_ids), date=datetime.now(UTC), chat=self.chat, from_user=self.user, **kw)

    async def send(self, text: str) -> None:
        entities = None
        if text.startswith("/"):
            from aiogram.types import MessageEntity

            entities = [MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))]
        await self.dp.feed_update(self.bot, Update(update_id=next(self._update_ids), message=self._message(text=text, entities=entities)))

    async def send_contact(self, phone: str) -> None:
        contact = Contact(phone_number=phone, first_name=self.user.first_name, user_id=self.user.id)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._update_ids), message=self._message(contact=contact)))

    async def press(self, data: str, photo: bool = False) -> None:
        msg = self._message(
            text=None if photo else "screen",
            photo=[PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)] if photo else None,
        )
        cb = CallbackQuery(id=str(next(self._update_ids)), from_user=self.user, chat_instance="ci", message=msg, data=data)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._update_ids), callback_query=cb))


@pytest.fixture
def client(dp, bot) -> Client:
    return Client(dp, bot, CLIENT_ID, "Іван Петренко")


@pytest.fixture
def owner(dp, bot) -> Client:
    return Client(dp, bot, OWNER_ID, "Власник Компанії")


@pytest.fixture
def stranger(dp, bot) -> Client:
    return Client(dp, bot, STRANGER_ID, "Сторонній Користувач")
