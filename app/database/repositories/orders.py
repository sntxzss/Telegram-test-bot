from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Order, OrderStatus


async def get_order(session: AsyncSession, order_id: int) -> Order | None:
    return await session.get(Order, order_id)


async def get_by_idempotency_key(session: AsyncSession, key: str) -> Order | None:
    return await session.scalar(select(Order).where(Order.idempotency_key == key))


async def list_orders(
    session: AsyncSession, *, user_id: int | None = None, status: str | None = None, limit: int, offset: int
) -> tuple[list[Order], int]:
    where = []
    if user_id is not None:
        where.append(Order.user_id == user_id)
    if status is not None:
        where.append(Order.status == status)
    total = await session.scalar(select(func.count(Order.id)).where(*where))
    orders = (
        await session.scalars(select(Order).where(*where).order_by(Order.id.desc()).limit(limit).offset(offset))
    ).all()
    return list(orders), total or 0


async def search_orders(session: AsyncSession, query: str, limit: int = 20) -> list[Order]:
    digits = "".join(ch for ch in query if ch.isdigit())
    if not digits:
        return []
    conditions = [Order.phone.like(f"%{digits[-9:]}%")] if len(digits) >= 5 else []
    if len(digits) <= 9:
        conditions.append(Order.order_number == int(digits))
    orders = await session.scalars(select(Order).where(or_(*conditions)).order_by(Order.id.desc()).limit(limit))
    return list(orders)


async def status_counts(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(select(Order.status, func.count(Order.id)).group_by(Order.status))).all()
    return {status: count for status, count in rows}


async def totals_since(session: AsyncSession, since_utc: datetime) -> tuple[int, int]:
    """(orders count, sum in kopecks) of non-cancelled orders created since the given moment."""
    row = (
        await session.execute(
            select(func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0)).where(
                Order.created_at >= since_utc, Order.status != OrderStatus.CANCELLED
            )
        )
    ).one()
    return row[0], row[1]
