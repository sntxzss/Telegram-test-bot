from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Order, User


async def get_or_create_user(session: AsyncSession, telegram_id: int, full_name: str, username: str | None) -> User:
    user = await session.scalar(select(User).where(User.telegram_id == telegram_id))
    if user is None:
        user = User(telegram_id=telegram_id, full_name=full_name[:255], username=username)
        session.add(user)
        await session.commit()
    elif user.full_name != full_name[:255] or user.username != username:
        user.full_name, user.username = full_name[:255], username
        await session.commit()
    return user


async def get_user(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def list_clients(session: AsyncSession, limit: int, offset: int) -> tuple[list[tuple[User, int, int]], int]:
    """Clients who placed at least one order: (user, orders_count, orders_total), newest first."""
    stmt = (
        select(User, func.count(Order.id), func.coalesce(func.sum(Order.total_amount), 0))
        .join(Order, Order.user_id == User.id)
        .group_by(User.id)
        .order_by(func.max(Order.created_at).desc())
    )
    total = await session.scalar(select(func.count(func.distinct(Order.user_id))))
    rows = (await session.execute(stmt.limit(limit).offset(offset))).all()
    return [(u, c, s) for u, c, s in rows], total or 0
