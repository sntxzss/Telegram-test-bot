"""Checkout: name -> phone -> delivery -> city -> branch/address -> comment -> summary -> confirm.

Prices are re-checked against the website before the summary and again on
confirmation; the order total is always computed on the server.
"""

import logging
import uuid

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import CartCb, CheckoutCb
from app.bot.states import Checkout
from app.bot.ui import show
from app.bot.views import admin_order_text, cart_changes_text, order_received_text, summary_text
from app.config import Settings
from app.database.models import User
from app.services import cart_service, order_service
from app.services.notification_service import NotificationService
from app.services.order_service import CheckoutForm
from app.services.sync_service import SyncService
from app.utils.formatting import DELIVERY_METHODS, e
from app.utils.validation import normalize_phone, validate_full_name, validate_text

logger = logging.getLogger(__name__)
router = Router(name="checkout")

DETAILS_PROMPTS = {
    "np_branch": "Вкажіть номер відділення Нової пошти (наприклад: 12):",
    "np_locker": "Вкажіть номер поштомату Нової пошти:",
    "np_courier": "Вкажіть адресу доставки (вулиця, будинок, квартира):",
}


def _form(data: dict) -> CheckoutForm:
    return CheckoutForm(
        customer_name=data["name"],
        phone=data["phone"],
        delivery_method=data["delivery"],
        city=data.get("city", ""),
        delivery_details=data.get("details", ""),
        comment=data.get("comment", ""),
    )


# ---- Start --------------------------------------------------------------------


@router.callback_query(CartCb.filter(F.action == "checkout"))
async def checkout_begin(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, db_user: User, sync_service: SyncService
) -> None:
    await callback.answer("Перевіряємо актуальність цін…")
    check = await cart_service.verify_cart(session, db_user.id, sync_service)
    if not check.lines:
        text = cart_changes_text(check) + "\n\n" if check.removed else ""
        await show(callback, text + "🛒 Кошик порожній — додайте товари з каталогу.", kb.cart_kb([]))
        return
    if check.has_changes:
        await show(callback, cart_changes_text(check), kb.cart_changed_kb())
        return
    await _ask_name(callback, state, db_user)


@router.callback_query(CheckoutCb.filter(F.action == "start"))
async def checkout_continue(callback: CallbackQuery, state: FSMContext, db_user: User) -> None:
    await callback.answer()
    await _ask_name(callback, state, db_user)


async def _ask_name(callback: CallbackQuery, state: FSMContext, user: User) -> None:
    await state.clear()
    await state.set_state(Checkout.name)
    try:
        await callback.message.delete()
    except Exception:  # noqa: BLE001 - message may be already gone
        pass
    await callback.message.answer(
        "📝 <b>Оформлення замовлення</b>\n\nКрок 1. Введіть ваше <b>ім'я та прізвище</b>:",
        reply_markup=kb.checkout_reply(user.checkout_name or ""),
    )


@router.message(F.text == kb.BTN_CANCEL_CHECKOUT)
async def checkout_cancel_text(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Оформлення скасовано. Товари залишилися в кошику.", reply_markup=kb.main_menu())


@router.callback_query(CheckoutCb.filter(F.action == "cancel"))
async def checkout_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer("Оформлення скасовано. Товари залишилися в кошику.", reply_markup=kb.main_menu())


# ---- Steps --------------------------------------------------------------------


@router.message(Checkout.name, F.text)
async def step_name(message: Message, state: FSMContext, db_user: User) -> None:
    name = validate_full_name(message.text)
    if name is None:
        await message.answer("Будь ласка, вкажіть ім'я та прізвище літерами, наприклад: <i>Іван Петренко</i>")
        return
    await state.update_data(name=name)
    await state.set_state(Checkout.phone)
    await message.answer(
        "Крок 2. Надішліть <b>номер телефону</b> — натисніть кнопку нижче або введіть вручну "
        "(наприклад: 067 123 45 67):",
        reply_markup=kb.checkout_reply(db_user.phone or "", request_contact=True),
    )


@router.message(Checkout.phone, F.contact | F.text)
async def step_phone(message: Message, state: FSMContext, settings: Settings) -> None:
    raw = message.contact.phone_number if message.contact else message.text
    if message.contact and message.contact.user_id not in (None, message.from_user.id):
        await message.answer("Будь ласка, надішліть власний номер або введіть його вручну.")
        return
    if message.contact and not raw.startswith("+"):
        raw = "+" + raw
    phone = normalize_phone(raw)
    if phone is None:
        await message.answer("Не вдалося розпізнати номер. Введіть у форматі <i>0671234567</i> або <i>+380671234567</i>.")
        return
    await state.update_data(phone=phone)
    await state.set_state(Checkout.delivery)
    await message.answer(f"✅ Телефон: {e(phone)}", reply_markup=kb.checkout_reply())
    await message.answer("Крок 3. Оберіть <b>спосіб доставки</b>:", reply_markup=kb.delivery_kb(bool(settings.pickup_address)))


@router.callback_query(Checkout.delivery, CheckoutCb.filter(F.action == "delivery"))
async def step_delivery(
    callback: CallbackQuery, callback_data: CheckoutCb, state: FSMContext, settings: Settings
) -> None:
    method = callback_data.value
    if method not in DELIVERY_METHODS or (method == "pickup" and not settings.pickup_address):
        await callback.answer("Оберіть спосіб доставки зі списку", show_alert=True)
        return
    await callback.answer()
    await callback.message.edit_text(f"Доставка: <b>{e(DELIVERY_METHODS[method])}</b>")
    if method == "pickup":
        await state.update_data(delivery=method, city="", details=settings.pickup_address)
        await _ask_comment(callback.message, state)
        return
    await state.update_data(delivery=method)
    await state.set_state(Checkout.city)
    await callback.message.answer("Крок 4. Вкажіть ваше <b>місто</b> (населений пункт):")


@router.message(Checkout.delivery)
async def step_delivery_text(message: Message, settings: Settings) -> None:
    await message.answer("Оберіть спосіб доставки кнопкою 👇", reply_markup=kb.delivery_kb(bool(settings.pickup_address)))


@router.message(Checkout.city, F.text)
async def step_city(message: Message, state: FSMContext) -> None:
    city = validate_text(message.text, 2, 60)
    if city is None:
        await message.answer("Вкажіть назву міста (від 2 до 60 символів).")
        return
    data = await state.update_data(city=city)
    await state.set_state(Checkout.details)
    await message.answer("Крок 5. " + DETAILS_PROMPTS[data["delivery"]])


@router.message(Checkout.details, F.text)
async def step_details(message: Message, state: FSMContext) -> None:
    details = validate_text(message.text, 1, 200)
    if details is None:
        await message.answer("Будь ласка, вкажіть дані доставки (до 200 символів).")
        return
    data = await state.get_data()
    if data["delivery"] in ("np_branch", "np_locker") and not any(ch.isdigit() for ch in details):
        await message.answer("Вкажіть номер цифрами, наприклад: 12")
        return
    if data["delivery"] in ("np_branch", "np_locker") and details.isdigit():
        details = f"№{details}"
    await state.update_data(details=details)
    await _ask_comment(message, state)


async def _ask_comment(message: Message, state: FSMContext) -> None:
    await state.set_state(Checkout.comment)
    await message.answer(
        "Останній крок. Додайте <b>коментар</b> до замовлення або натисніть «Без коментаря»:",
        reply_markup=kb.checkout_reply(kb.BTN_NO_COMMENT),
    )


@router.message(Checkout.comment, F.text)
async def step_comment(
    message: Message, state: FSMContext, session: AsyncSession, db_user: User, sync_service: SyncService
) -> None:
    comment = "" if message.text == kb.BTN_NO_COMMENT else validate_text(message.text, 1, 500)
    if comment is None:
        await message.answer("Коментар занадто довгий — максимум 500 символів.")
        return
    await state.update_data(comment=comment)
    await message.answer("⏳ Перевіряємо ціни та наявність…", reply_markup=ReplyKeyboardRemove())
    check = await cart_service.verify_cart(session, db_user.id, sync_service)
    if not check.lines:
        await state.clear()
        await message.answer(cart_changes_text(check) + "\n\nКошик порожній — оформлення скасовано.", reply_markup=kb.main_menu())
        return
    notice = cart_changes_text(check) + "\n\n" if check.has_changes else ""
    await _show_summary(message, state, check, notice)


async def _show_summary(message: Message, state: FSMContext, check: cart_service.CartCheck, notice: str) -> None:
    data = await state.update_data(
        fingerprint=check.fingerprint, idempotency_key=(await state.get_data()).get("idempotency_key") or uuid.uuid4().hex
    )
    await state.set_state(Checkout.confirm)
    await message.answer(summary_text(_form(data), check, notice.strip()), reply_markup=kb.summary_kb())


@router.message(Checkout.name)
@router.message(Checkout.city)
@router.message(Checkout.details)
@router.message(Checkout.comment)
async def step_need_text(message: Message) -> None:
    await message.answer("Будь ласка, надішліть відповідь текстом.")


# ---- Confirm --------------------------------------------------------------------


@router.callback_query(Checkout.confirm, CheckoutCb.filter(F.action == "confirm"))
async def checkout_confirm(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, db_user: User,
    settings: Settings, sync_service: SyncService, notifier: NotificationService,
) -> None:
    await callback.answer("Оформлюємо…")
    data = await state.get_data()
    check = await cart_service.verify_cart(session, db_user.id, sync_service)
    if not check.lines:
        await state.clear()
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.message.answer("Кошик порожній — оформлення скасовано.", reply_markup=kb.main_menu())
        return
    if check.has_changes or check.fingerprint != data.get("fingerprint"):
        await callback.message.edit_reply_markup(reply_markup=None)
        notice = (cart_changes_text(check) if check.has_changes else "⚠️ <b>Склад кошика змінився.</b>") + (
            "\n\nПеревірте замовлення та підтвердіть ще раз."
        )
        await _show_summary(callback.message, state, check, notice)
        return

    order, created = await order_service.create_order(
        session, db_user, _form(data), check, data["idempotency_key"], settings.order_number_offset
    )
    await state.clear()
    await callback.message.edit_reply_markup(reply_markup=None)
    if not created:
        await callback.message.answer(f"Заявку №{order.order_number} вже оформлено.", reply_markup=kb.main_menu())
        return
    await callback.message.answer(order_received_text(order), reply_markup=kb.main_menu())

    await session.refresh(order, ["user", "items", "history"])
    if settings.owner_telegram_id:
        await notifier.notify_owner(
            admin_order_text(order, settings.timezone, title="🆕 НОВЕ ЗАМОВЛЕННЯ"), kb.admin_order_kb(order)
        )
    else:
        logger.warning("OWNER_TELEGRAM_ID is not set: owner was not notified about order #%s", order.order_number)


@router.callback_query(CheckoutCb.filter(F.action == "confirm"))
async def checkout_confirm_stale(callback: CallbackQuery) -> None:
    await callback.answer("Це замовлення вже оформлено або оформлення скасовано.", show_alert=True)
