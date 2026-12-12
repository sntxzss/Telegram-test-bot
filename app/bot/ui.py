"""Helpers to show a screen by editing the current message (or replacing it when
switching between text and photo), and to send product photos robustly."""

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message, URLInputFile

logger = logging.getLogger(__name__)

# image URL -> Telegram file_id, so each photo is uploaded only once
_photo_cache: dict[str, str] = {}


def _remember(url: str, message: Message | bool | None) -> None:
    if isinstance(message, Message) and message.photo:
        _photo_cache[url] = message.photo[-1].file_id


async def _safe_delete(message: Message) -> None:
    try:
        await message.delete()
    except TelegramBadRequest:
        pass


async def send_photo(bot: Bot, chat_id: int, url: str, caption: str, kb: InlineKeyboardMarkup | None) -> Message:
    """Send a photo by cached file_id, by URL, or by downloading and uploading it
    (Telegram cannot fetch some formats such as WebP by URL). Falls back to text."""
    for media in (_photo_cache.get(url), url, URLInputFile(url, filename="photo.jpg")):
        if media is None:
            continue
        try:
            msg = await bot.send_photo(chat_id, media, caption=caption, reply_markup=kb)
            _remember(url, msg)
            return msg
        except TelegramBadRequest as exc:
            logger.info("send_photo failed for %s (%s), trying next method", url, exc)
            _photo_cache.pop(url, None)
    return await bot.send_message(chat_id, caption, reply_markup=kb)


async def _edit_photo(message: Message, url: str, caption: str, kb: InlineKeyboardMarkup | None) -> bool:
    for media in (_photo_cache.get(url), url, URLInputFile(url, filename="photo.jpg")):
        if media is None:
            continue
        try:
            result = await message.edit_media(InputMediaPhoto(media=media, caption=caption), reply_markup=kb)
            _remember(url, result)
            return True
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return True
            _photo_cache.pop(url, None)
    return False


async def show(
    event: CallbackQuery | Message,
    text: str,
    kb: InlineKeyboardMarkup | None = None,
    photo: str | None = None,
) -> None:
    """Display a screen. For button presses the current message is edited in place."""
    if isinstance(event, Message):
        if photo:
            await send_photo(event.bot, event.chat.id, photo, text, kb)
        else:
            await event.answer(text, reply_markup=kb)
        return

    message = event.message
    if not isinstance(message, Message):  # message too old / inaccessible
        if photo:
            await send_photo(event.bot, event.from_user.id, photo, text, kb)
        else:
            await event.bot.send_message(event.from_user.id, text, reply_markup=kb)
        return

    if photo and message.photo:
        if await _edit_photo(message, photo, text, kb):
            return
    elif not photo and message.text:
        try:
            await message.edit_text(text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
    # type of content changes (text <-> photo) or editing failed: replace the message
    await _safe_delete(message)
    if photo:
        await send_photo(event.bot, message.chat.id, photo, text, kb)
    else:
        await event.bot.send_message(message.chat.id, text, reply_markup=kb)
