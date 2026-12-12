from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.models import Cart, CartItem


async def get_cart(session: AsyncSession, user_id: int, create: bool = False) -> Cart | None:
    cart = await session.scalar(
        select(Cart).where(Cart.user_id == user_id).options(selectinload(Cart.items).joinedload(CartItem.product))
    )
    if cart is None and create:
        cart = Cart(user_id=user_id, items=[])
        session.add(cart)
        await session.flush()
    return cart


async def get_item(session: AsyncSession, user_id: int, item_id: int) -> CartItem | None:
    """Cart item, only if it belongs to this user's cart."""
    return await session.scalar(
        select(CartItem).join(Cart).where(CartItem.id == item_id, Cart.user_id == user_id)
    )


async def clear_cart(session: AsyncSession, cart_id: int) -> None:
    await session.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
