from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import CartCb
from app.bot.ui import show
from app.bot.views import cart_text
from app.database.models import User
from app.services import cart_service

router = Router(name="cart")


async def render_cart(event: Message | CallbackQuery, session: AsyncSession, user: User) -> None:
    lines = await cart_service.get_lines(session, user.id)
    await show(event, cart_text(lines), kb.cart_kb(lines))


@router.message(F.text == kb.BTN_CART)
async def cart_menu(message: Message, state: FSMContext, session: AsyncSession, db_user: User) -> None:
    await state.clear()
    await render_cart(message, session, db_user)


@router.callback_query(CartCb.filter(F.action == "show"))
async def cart_show(callback: CallbackQuery, state: FSMContext, session: AsyncSession, db_user: User) -> None:
    await callback.answer()
    await state.clear()
    await render_cart(callback, session, db_user)


@router.callback_query(CartCb.filter(F.action.in_({"inc", "dec"})))
async def cart_change(callback: CallbackQuery, callback_data: CartCb, session: AsyncSession, db_user: User) -> None:
    await cart_service.change_quantity(session, db_user.id, callback_data.id, 1 if callback_data.action == "inc" else -1)
    await callback.answer()
    await render_cart(callback, session, db_user)


@router.callback_query(CartCb.filter(F.action == "del"))
async def cart_delete(callback: CallbackQuery, callback_data: CartCb, session: AsyncSession, db_user: User) -> None:
    await cart_service.remove_item(session, db_user.id, callback_data.id)
    await callback.answer("Товар видалено")
    await render_cart(callback, session, db_user)


@router.callback_query(CartCb.filter(F.action == "clear"))
async def cart_clear_ask(callback: CallbackQuery) -> None:
    await callback.answer()
    await show(callback, "Очистити кошик повністю?", kb.confirm_clear_kb())


@router.callback_query(CartCb.filter(F.action == "clear_yes"))
async def cart_clear(callback: CallbackQuery, session: AsyncSession, db_user: User) -> None:
    await cart_service.clear(session, db_user.id)
    await callback.answer("Кошик очищено")
    await render_cart(callback, session, db_user)
