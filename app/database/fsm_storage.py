"""aiogram FSM storage backed by the application database (no Redis needed)."""

from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import FsmRecord


def _key(k: StorageKey) -> str:
    return f"{k.bot_id}:{k.chat_id}:{k.user_id}:{k.thread_id or ''}:{k.business_connection_id or ''}:{k.destiny}"


class DbStorage(BaseStorage):
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def _upsert(self, key: StorageKey, **values: Any) -> None:
        async with self._sessionmaker() as session:
            record = await session.get(FsmRecord, _key(key))
            if record is None:
                record = FsmRecord(key=_key(key), state=None, data={})
                session.add(record)
            for name, value in values.items():
                setattr(record, name, value)
            if record.state is None and not record.data:  # nothing left to keep
                if record in session.new:
                    session.expunge(record)
                else:
                    await session.delete(record)
            await session.commit()

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        value = state.state if isinstance(state, State) else state
        await self._upsert(key, state=value)

    async def get_state(self, key: StorageKey) -> str | None:
        async with self._sessionmaker() as session:
            record = await session.get(FsmRecord, _key(key))
            return record.state if record else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        await self._upsert(key, data=dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        async with self._sessionmaker() as session:
            record = await session.get(FsmRecord, _key(key))
            return dict(record.data or {}) if record else {}

    async def close(self) -> None:
        pass
