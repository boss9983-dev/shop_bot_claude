import json
from typing import Any, Dict, Mapping, Optional

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey

from db import FsmRow, Session


def _k(key: StorageKey) -> str:
    return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.thread_id or 0}:{key.destiny}"


class DbStorage(BaseStorage):
    """Хранит состояния диалогов в базе: перезапуск сервера их не стирает."""

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        st = state.state if isinstance(state, State) else state
        async with Session() as s:
            row = await s.get(FsmRow, _k(key))
            if row is None:
                if st is not None:
                    s.add(FsmRow(key=_k(key), state=st, data="{}"))
            else:
                row.state = st
                if st is None and row.data in ("", "{}"):
                    await s.delete(row)
            await s.commit()

    async def get_state(self, key: StorageKey) -> Optional[str]:
        async with Session() as s:
            row = await s.get(FsmRow, _k(key))
        return row.state if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        payload = json.dumps(dict(data), ensure_ascii=False)
        async with Session() as s:
            row = await s.get(FsmRow, _k(key))
            if row is None:
                if data:
                    s.add(FsmRow(key=_k(key), state=None, data=payload))
            elif not data and row.state is None:
                await s.delete(row)
            else:
                row.data = payload
            await s.commit()

    async def get_data(self, key: StorageKey) -> Dict[str, Any]:
        async with Session() as s:
            row = await s.get(FsmRow, _k(key))
        return json.loads(row.data) if row and row.data else {}

    async def close(self) -> None:
        return None
