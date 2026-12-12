"""Client -> owner messages (consultations, product and order questions)."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import SupportCb
from app.bot.states import Support
from app.config import Settings
from app.database.models import Sender, User
from app.database.repositories import catalog as catalog_repo
from app.database.repositories import messages as message_repo
from app.database.repositories import orders as order_repo
from app.services.notification_service import NotificationService
from app.utils.formatting import e, truncate

router = Router(name="support")

ASK_TEXT = "💬 Напишіть ваше питання одним повідомленням — ми передамо його менеджеру.\nМожна надіслати й фото."


async def _start(target: Message, state: FSMContext, order_id: int = 0, product_id: int = 0, intro: str = "") -> None:
    await state.clear()
    await state.set_state(Support.message)
    await state.update_data(order_id=order_id, product_id=product_id)
    await target.answer((intro + "\n\n" if intro else "") + ASK_TEXT, reply_markup=kb.support_cancel_kb())


@router.message(F.text == kb.BTN_SUPPORT)
async def support_menu(message: Message, state: FSMContext) -> None:
    await _start(message, state)


@router.callback_query(SupportCb.filter(F.action == "ask"))
async def support_ask(
    callback: CallbackQuery, callback_data: SupportCb, state: FSMContext, session: AsyncSession, db_user: User
) -> None:
    await callback.answer()
    intro = ""
    order_id = product_id = 0
    if callback_data.product:
        product = await catalog_repo.get_product(session, callback_data.product)
        if product:
            product_id = product.id
            intro = f"Питання щодо товару: <b>{e(product.name)}</b>"
    if callback_data.order:
        order = await order_repo.get_order(session, callback_data.order)
        if order and order.user_id == db_user.id:
            order_id = order.id
            intro = f"Питання щодо замовлення <b>№{order.order_number}</b>"
    await _start(callback.message, state, order_id, product_id, intro)


@router.callback_query(SupportCb.filter(F.action == "cancel"))
async def support_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Скасовано")
    await callback.message.edit_reply_markup(reply_markup=None)


async def forward_to_owner(
    message: Message, text: str, session: AsyncSession, user: User, notifier: NotificationService,
    settings: Settings, order_id: int = 0, product_id: int = 0,
) -> None:
    header = [f"💬 <b>Повідомлення від клієнта</b>", f"Ім'я: {e(user.full_name or '—')}"]
    if user.username:
        header.append(f"Username: @{e(user.username)}")
    header.append(f'Telegram ID: <a href="tg://user?id={user.telegram_id}">{user.telegram_id}</a>')
    if user.phone:
        header.append(f"Телефон: {e(user.phone)}")
    if product_id:
        product = await catalog_repo.get_product(session, product_id)
        if product:
            header.append(f"Товар: {e(product.name)}")
    if order_id:
        order = await order_repo.get_order(session, order_id)
        if order:
            header.append(f"Замовлення: №{order.order_number}")
    body = "\n".join(header)
    if text:
        body += "\n\n" + e(truncate(text, 3500))
    await message_repo.add_message(session, user.id, Sender.CLIENT, text or "[медіа]", order_id or None)
    if not settings.owner_telegram_id:
        return
    await notifier.notify_owner(body, kb.admin_incoming_kb(user.id, order_id or None))
    if not message.text:  # photo/document/voice: forward the media itself too
        await notifier.copy_to_owner(message.chat.id, message.message_id)


@router.message(Support.message)
async def support_message(
    message: Message, state: FSMContext, session: AsyncSession, db_user: User,
    notifier: NotificationService, settings: Settings,
) -> None:
    data = await state.get_data()
    text = message.text or message.caption or ""
    await forward_to_owner(
        message, text, session, db_user, notifier, settings, data.get("order_id", 0), data.get("product_id", 0)
    )
    await state.clear()
    await message.answer(
        "✅ Повідомлення надіслано менеджеру. Ми відповімо вам тут, у боті, найближчим часом.",
        reply_markup=kb.main_menu(),
    )


# ---- Free text outside any dialog ------------------------------------------------


@router.message(F.text & ~F.text.startswith("/"))
async def free_text(message: Message, state: FSMContext) -> None:
    await state.set_state(Support.confirm_free_text)
    await state.update_data(free_text=message.text[:3500])
    await message.answer("Надіслати це повідомлення менеджеру?", reply_markup=kb.free_text_kb())


@router.callback_query(Support.confirm_free_text, SupportCb.filter(F.action == "send_free"))
async def free_text_send(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession, db_user: User,
    notifier: NotificationService, settings: Settings,
) -> None:
    text = (await state.get_data()).get("free_text", "")
    await state.clear()
    await callback.answer()
    await callback.message.edit_text("✅ Повідомлення надіслано менеджеру. Ми відповімо вам тут, у боті.")
    if text:
        await forward_to_owner(callback.message, text, session, db_user, notifier, settings)


@router.callback_query(SupportCb.filter(F.action == "send_free"))
async def free_text_stale(callback: CallbackQuery) -> None:
    await callback.answer("Повідомлення вже надіслано.")


@router.message()
async def fallback(message: Message) -> None:
    await message.answer("Оберіть розділ у меню 👇", reply_markup=kb.main_menu())
