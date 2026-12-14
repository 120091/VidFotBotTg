import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aiogram.fsm.storage.base import StorageKey
from database.fsm_storage import DatabaseFSMStorage


class FSMStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_state_and_data_persist_across_storage_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "fsm.db"

            def connect():
                conn = sqlite3.connect(db_path, isolation_level=None)
                conn.row_factory = sqlite3.Row
                return conn

            key = StorageKey(bot_id=100, chat_id=200, user_id=200, destiny="default")
            first = DatabaseFSMStorage(connect)
            await first.set_state(key, "Donate:amount")
            await first.set_data(key, {"amount": "17", "caption": "Привет"})
            await first.close()

            second = DatabaseFSMStorage(connect)
            self.assertEqual(await second.get_state(key), "Donate:amount")
            self.assertEqual(await second.get_data(key), {"amount": "17", "caption": "Привет"})
            await second.set_state(key, None)
            self.assertIsNone(await second.get_state(key))
            self.assertEqual(await second.get_data(key), {"amount": "17", "caption": "Привет"})
            await second.close()

    async def test_state_keys_are_isolated_by_bot_and_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "fsm.db"

            def connect():
                conn = sqlite3.connect(db_path, isolation_level=None)
                conn.row_factory = sqlite3.Row
                return conn

            storage = DatabaseFSMStorage(connect)
            first = StorageKey(bot_id=1, chat_id=4, user_id=4, destiny="default")
            second = StorageKey(bot_id=2, chat_id=4, user_id=4, destiny="default")
            await storage.set_state(first, "one")
            await storage.set_state(second, "two")
            self.assertEqual(await storage.get_state(first), "one")
            self.assertEqual(await storage.get_state(second), "two")
            await storage.close()


if __name__ == "__main__":
    unittest.main()
