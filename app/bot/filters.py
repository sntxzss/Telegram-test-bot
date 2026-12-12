from aiogram.filters import BaseFilter
from aiogram.types import TelegramObject, User

from app.config import Settings


class IsOwner(BaseFilter):
    """Passes only for the Telegram user configured as OWNER_TELEGRAM_ID."""

    async def __call__(self, event: TelegramObject, settings: Settings, event_from_user: User | None = None) -> bool:
        return bool(settings.owner_telegram_id) and event_from_user is not None and (
            event_from_user.id == settings.owner_telegram_id
        )
