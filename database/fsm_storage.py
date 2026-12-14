"""Persistent aiogram FSM state for serverless/multi-instance deployments.

The previous MemoryStorage lost conversations on every function cold start.
This backend stores state and JSON data in the configured main database, keyed by
all aiogram StorageKey fields (including bot id, chat/user/thread and destiny).
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Callable

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey


class DatabaseFSMStorage(BaseStorage):
    def __init__(self, connection_factory: Callable, table: str = "fsm_state"):
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", table):
            raise ValueError("Invalid FSM table name")
        self._connection_factory = connection_factory
        self._table = table
        self._ready = False
        self._ready_lock = asyncio.Lock()

    def _key(self, key: StorageKey) -> str:
        payload = {
            "bot_id": key.bot_id,
            "chat_id": key.chat_id,
            "user_id": key.user_id,
            "thread_id": key.thread_id,
            "business_connection_id": key.business_connection_id,
            "destiny": key.destiny,
            "is_guest": key.is_guest,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def _ensure(self):
        if self._ready:
            return
        conn = self._connection_factory()
        try:
            conn.execute(f"""CREATE TABLE IF NOT EXISTS {self._table} (
                fsm_key TEXT PRIMARY KEY,
                state TEXT,
                data TEXT NOT NULL DEFAULT '{{}}',
                updated_at TEXT NOT NULL
            )""")
        finally:
            conn.close()
        self._ready = True

    def _run(self, operation):
        self._ensure()
        conn = self._connection_factory()
        try:
            return operation(conn)
        finally:
            conn.close()

    async def set_state(self, key: StorageKey, state: str | State | None = None) -> None:
        state_value = state.state if isinstance(state, State) else state
        fsm_key = self._key(key)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await asyncio.to_thread(
            self._run,
            lambda conn: conn.execute(
                f"""INSERT INTO {self._table} (fsm_key, state, data, updated_at)
                    VALUES (?, ?, '{{}}', ?)
                    ON CONFLICT(fsm_key) DO UPDATE SET state = excluded.state,
                        updated_at = excluded.updated_at""",
                (fsm_key, state_value, timestamp),
            ),
        )

    async def get_state(self, key: StorageKey) -> str | None:
        fsm_key = self._key(key)
        row = await asyncio.to_thread(
            self._run,
            lambda conn: conn.execute(
                f"SELECT state FROM {self._table} WHERE fsm_key = ?", (fsm_key,)
            ).fetchone(),
        )
        return row["state"] if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, object]) -> None:
        fsm_key = self._key(key)
        payload = json.dumps(dict(data), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await asyncio.to_thread(
            self._run,
            lambda conn: conn.execute(
                f"""INSERT INTO {self._table} (fsm_key, state, data, updated_at)
                    VALUES (?, NULL, ?, ?)
                    ON CONFLICT(fsm_key) DO UPDATE SET data = excluded.data,
                        updated_at = excluded.updated_at""",
                (fsm_key, payload, timestamp),
            ),
        )

    async def get_data(self, key: StorageKey) -> dict[str, object]:
        fsm_key = self._key(key)
        row = await asyncio.to_thread(
            self._run,
            lambda conn: conn.execute(
                f"SELECT data FROM {self._table} WHERE fsm_key = ?", (fsm_key,)
            ).fetchone(),
        )
        if not row:
            return {}
        try:
            value = json.loads(row["data"] or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    async def close(self) -> None:
        return None
