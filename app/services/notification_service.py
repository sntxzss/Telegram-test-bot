"""Sending messages to the owner and to clients, with Telegram error handling."""

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup

logger = logging.getLogger(__name__)


class NotificationService:
    def __init__(self, bot: Bot, owner_telegram_id: int) -> None:
        self.bot = bot
        self.owner_id = owner_telegram_id

    async def send(self, chat_id: int, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> bool:
        for attempt in range(2):
            try:
                await self.bot.send_message(chat_id, text, reply_markup=reply_markup)
                return True
            except TelegramRetryAfter as exc:
                if attempt:
                    break
                await asyncio.sleep(min(exc.retry_after, 30))
            except TelegramForbiddenError:
                logger.info("Chat %s blocked the bot; message not delivered", chat_id)
                return False
            except TelegramAPIError as exc:
                logger.warning("Failed to send message to %s: %s", chat_id, exc)
                return False
        return False

    async def notify_owner(self, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> bool:
        ok = await self.send(self.owner_id, text, reply_markup)
        if not ok:
            logger.error("Could not notify the owner (OWNER_TELEGRAM_ID=%s). Has the owner pressed /start?", self.owner_id)
        return ok

    async def copy_to_owner(self, from_chat_id: int, message_id: int) -> bool:
        try:
            await self.bot.copy_message(self.owner_id, from_chat_id, message_id)
            return True
        except TelegramAPIError as exc:
            logger.warning("Failed to copy message to owner: %s", exc)
            return False
