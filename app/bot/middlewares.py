import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject, User
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.repositories.users import get_or_create_user


class DbSessionMiddleware(BaseMiddleware):
    """Provides `session` and `db_user` (the registered client) to handlers."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.sessionmaker() as session:
            data["session"] = session
            tg_user: User | None = data.get("event_from_user")
            if tg_user is not None and not tg_user.is_bot:
                data["db_user"] = await get_or_create_user(
                    session, tg_user.id, tg_user.full_name or "", tg_user.username
                )
            return await handler(event, data)


class ThrottleCallbacksMiddleware(BaseMiddleware):
    """Ignores the same button pressed twice within a short interval (double taps)."""

    def __init__(self, interval: float = 0.8) -> None:
        self.interval = interval
        self._last: dict[tuple[int, str], float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, CallbackQuery):
            key = (event.from_user.id, event.data or "")
            now = time.monotonic()
            if now - self._last.get(key, 0) < self.interval:
                await event.answer()
                return None
            self._last[key] = now
            if len(self._last) > 10_000:
                self._last = {k: v for k, v in self._last.items() if now - v < self.interval}
        return await handler(event, data)
