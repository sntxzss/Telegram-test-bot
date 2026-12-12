from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Message, Sender


async def add_message(
    session: AsyncSession, user_id: int, sender: Sender, text: str, order_id: int | None = None
) -> Message:
    msg = Message(user_id=user_id, sender=sender, message_text=text, order_id=order_id)
    session.add(msg)
    await session.commit()
    return msg


async def latest_threads(session: AsyncSession, limit: int = 15) -> list[Message]:
    """The latest message of each client conversation, newest first."""
    last_ids = select(func.max(Message.id)).group_by(Message.user_id).scalar_subquery()
    return list(
        await session.scalars(select(Message).where(Message.id.in_(last_ids)).order_by(Message.id.desc()).limit(limit))
    )


async def thread(session: AsyncSession, user_id: int, limit: int = 8) -> list[Message]:
    msgs = await session.scalars(
        select(Message).where(Message.user_id == user_id).order_by(Message.id.desc()).limit(limit)
    )
    return list(reversed(list(msgs)))
