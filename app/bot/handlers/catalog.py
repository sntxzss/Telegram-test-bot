import math

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.callbacks import CatCb, ProdCb
from app.bot.ui import show
from app.bot.views import product_caption, product_info_text
from app.config import Settings
from app.database.models import User
from app.database.repositories import catalog as catalog_repo
from app.services import cart_service
from app.utils.formatting import e

router = Router(name="catalog")
PAGE_SIZE = 8

UNAVAILABLE = (
    "😔 Каталог тимчасово недоступний — не вдалося отримати дані із сайту.\n"
    "Спробуйте трохи пізніше або перегляньте товари на сайті."
)


async def _show_root(event: Message | CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    categories = await catalog_repo.list_categories(session, None)
    if not categories:
        await show(event, UNAVAILABLE, kb.catalog_unavailable_kb(settings.website_url))
        return
    await show(event, "🛍 <b>Каталог товарів</b>\n\nОберіть категорію:", kb.categories_kb(categories, None))


@router.message(F.text == kb.BTN_CATALOG)
async def catalog_menu(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    await state.clear()
    await _show_root(message, session, settings)


@router.callback_query(CatCb.filter())
async def open_category(
    callback: CallbackQuery, callback_data: CatCb, session: AsyncSession, settings: Settings
) -> None:
    await callback.answer()
    if callback_data.id == 0:
        await _show_root(callback, session, settings)
        return
    category = await catalog_repo.get_category(session, callback_data.id)
    if category is None or not category.is_active:
        await _show_root(callback, session, settings)
        return
    subcats = await catalog_repo.list_categories(session, category.id)
    page = max(callback_data.page, 0)
    products, total = await catalog_repo.list_products(session, category.id, PAGE_SIZE, page * PAGE_SIZE)
    pages = max(1, math.ceil(total / PAGE_SIZE))
    text = f"📂 <b>{e(category.name)}</b>\n\n"
    text += "Оберіть товар:" if products or subcats else "У цій категорії поки немає товарів."
    if any(not p.is_orderable for p in products):
        text += "\n\n⏳ — немає в наявності"
    await show(callback, text, kb.category_kb(subcats, products, category, page, pages))


async def _show_product(callback: CallbackQuery, product_id: int, index: int, session: AsyncSession, settings: Settings) -> None:
    product = await catalog_repo.get_product(session, product_id)
    if product is None or not product.is_active:
        await callback.answer("Цей товар більше недоступний.", show_alert=True)
        return
    await callback.answer()
    images = product.images or []
    index = index % len(images) if images else 0
    await show(
        callback,
        product_caption(product, settings),
        kb.product_kb(product, index),
        photo=images[index] if images else None,
    )


@router.callback_query(ProdCb.filter(F.action.in_({"open", "photo"})))
async def open_product(callback: CallbackQuery, callback_data: ProdCb, session: AsyncSession, settings: Settings) -> None:
    await _show_product(callback, callback_data.id, callback_data.i, session, settings)


@router.callback_query(ProdCb.filter(F.action == "info"))
async def product_info(callback: CallbackQuery, callback_data: ProdCb, session: AsyncSession) -> None:
    product = await catalog_repo.get_product(session, callback_data.id)
    if product is None or not product.is_active:
        await callback.answer("Цей товар більше недоступний.", show_alert=True)
        return
    await callback.answer()
    await show(callback, product_info_text(product), kb.product_info_kb(product))


@router.callback_query(ProdCb.filter(F.action == "add"))
async def add_to_cart(callback: CallbackQuery, callback_data: ProdCb, session: AsyncSession, db_user: User) -> None:
    ok, text = await cart_service.add_to_cart(session, db_user.id, callback_data.id)
    await callback.answer(text, show_alert=not ok)
