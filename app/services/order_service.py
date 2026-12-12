"""Order creation (transactional, idempotent) and status management."""

import logging
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Order, OrderHistory, OrderItem, OrderStatus, User, utcnow
from app.database.repositories import carts as cart_repo
from app.database.repositories import orders as order_repo
from app.services.cart_service import CartCheck
from app.utils.formatting import fmt_dt

logger = logging.getLogger(__name__)

ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    OrderStatus.NEW: (OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.SHIPPED, OrderStatus.CANCELLED),
    OrderStatus.CONFIRMED: (OrderStatus.PROCESSING, OrderStatus.SHIPPED, OrderStatus.CANCELLED),
    OrderStatus.PROCESSING: (OrderStatus.SHIPPED, OrderStatus.CANCELLED),
    OrderStatus.SHIPPED: (OrderStatus.COMPLETED, OrderStatus.CANCELLED),
    OrderStatus.COMPLETED: (),
    OrderStatus.CANCELLED: (),
}

CLIENT_STATUS_MESSAGES = {
    OrderStatus.CONFIRMED: "✅ Ваше замовлення №{n} підтверджено. Дякуємо!",
    OrderStatus.PROCESSING: "🛠 Замовлення №{n} в обробці.",
    OrderStatus.SHIPPED: "🚚 Замовлення №{n} відправлено.",
    OrderStatus.COMPLETED: "🎉 Замовлення №{n} виконано. Дякуємо, що обрали ДІА-Н!",
    OrderStatus.CANCELLED: "❌ Замовлення №{n} скасовано.\nЯкщо маєте питання — натисніть «💬 Консультація».",
}


class EmptyCartError(Exception):
    pass


@dataclass
class CheckoutForm:
    customer_name: str
    phone: str
    delivery_method: str
    city: str = ""
    delivery_details: str = ""
    comment: str = ""


async def create_order(
    session: AsyncSession, user: User, form: CheckoutForm, check: CartCheck, idempotency_key: str, number_offset: int
) -> tuple[Order, bool]:
    """Create the order from a verified cart in a single transaction.
    Returns (order, created). A repeated call with the same key returns the existing order."""
    existing = await order_repo.get_by_idempotency_key(session, idempotency_key)
    if existing is not None:
        return existing, False
    if not check.lines:
        raise EmptyCartError

    order = Order(
        idempotency_key=idempotency_key,
        user_id=user.id,
        status=OrderStatus.NEW,
        customer_name=form.customer_name,
        phone=form.phone,
        city=form.city,
        delivery_method=form.delivery_method,
        delivery_details=form.delivery_details,
        comment=form.comment,
        total_amount=check.total,
        prices_verified=check.verified_online,
        items=[
            OrderItem(
                product_external_id=line.product_external_id,
                product_name=line.name,
                sku=line.sku,
                quantity=line.quantity,
                unit_price=line.unit_price,
                total_price=line.total,
            )
            for line in check.lines
        ],
        history=[OrderHistory(old_status=None, new_status=OrderStatus.NEW)],
    )
    try:
        session.add(order)
        await session.flush()
        order.order_number = number_offset + order.id
        cart = await cart_repo.get_cart(session, user.id)
        if cart:
            await cart_repo.clear_cart(session, cart.id)
        user.phone = form.phone
        user.checkout_name = form.customer_name
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing = await order_repo.get_by_idempotency_key(session, idempotency_key)
        if existing is not None:
            return existing, False
        raise
    logger.info("Order #%s created (user_id=%s, total=%s)", order.order_number, user.id, order.total_amount)
    return order, True


async def change_status(session: AsyncSession, order: Order, new_status: str) -> bool:
    if new_status not in ALLOWED_TRANSITIONS.get(order.status, ()):
        return False
    order.history.append(OrderHistory(old_status=order.status, new_status=new_status))
    order.status = new_status
    await session.commit()
    logger.info("Order #%s status -> %s", order.order_number, new_status)
    return True


async def add_internal_note(session: AsyncSession, order: Order, text: str, tz: str) -> None:
    line = f"[{fmt_dt(utcnow(), tz)}] {text}"
    order.internal_note = f"{order.internal_note}\n{line}".strip()
    await session.commit()
