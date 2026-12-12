import logging

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ErrorEvent

logger = logging.getLogger(__name__)
router = Router(name="errors")

ERROR_TEXT = "😔 Сталася помилка. Спробуйте ще раз або напишіть нам через «💬 Консультація»."


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    logger.error("Error while handling update %s: %r", event.update.update_id, event.exception, exc_info=event.exception)
    update = event.update
    try:
        if update.callback_query:
            await update.callback_query.answer(ERROR_TEXT, show_alert=True)
        elif update.message:
            await update.message.answer(ERROR_TEXT)
    except TelegramAPIError:
        pass
    return True
