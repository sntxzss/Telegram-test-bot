import math

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import MyOrderCb
from app.bot.ui import show
from app.bot.views import client_order_text
from app.config import Settings
from app.database.models import User
from app.database.repositories import orders as order_repo

router = Router(name="orders")
PAGE_SIZE = 6


async def _render_list(event: Message | CallbackQuery, session: AsyncSession, user: User, settings: Settings, page: int) -> None:
    orders, total = await order_repo.list_orders(session, user_id=user.id, limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    if not total:
        await show(event, "📦 У вас ще немає замовлень.\n\nОберіть товари в «🛍 Каталог товарів».")
        return
    pages = max(1, math.ceil(total / PAGE_SIZE))
    await show(event, "📦 <b>Мої замовлення</b>\n\nОберіть замовлення:", kb.my_orders_kb(orders, page, pages, settings.timezone))


@router.message(F.text == kb.BTN_ORDERS)
async def my_orders(message: Message, state: FSMContext, session: AsyncSession, db_user: User, settings: Settings) -> None:
    await state.clear()
    await _render_list(message, session, db_user, settings, 0)


@router.callback_query(MyOrderCb.filter(F.action == "list"))
async def my_orders_page(
    callback: CallbackQuery, callback_data: MyOrderCb, session: AsyncSession, db_user: User, settings: Settings
) -> None:
    await callback.answer()
    await _render_list(callback, session, db_user, settings, max(callback_data.page, 0))


@router.callback_query(MyOrderCb.filter(F.action == "open"))
async def my_order(
    callback: CallbackQuery, callback_data: MyOrderCb, session: AsyncSession, db_user: User, settings: Settings
) -> None:
    order = await order_repo.get_order(session, callback_data.id)
    if order is None or order.user_id != db_user.id:  # clients see only their own orders
        await callback.answer("Замовлення не знайдено", show_alert=True)
        return
    await callback.answer()
    await show(callback, client_order_text(order, settings.timezone), kb.my_order_kb(order))
