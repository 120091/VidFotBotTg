import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import webhooks


class WebhookDedupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "webhooks.db"

        @contextmanager
        def conn_ctx():
            conn = sqlite3.connect(self.path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
            finally:
                conn.close()

        self.patch = patch.object(webhooks, "conn_ctx", conn_ctx)
        self.patch.start()
        webhooks.ensure_schema()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_duplicate_processed_updates_are_ignored(self):
        self.assertEqual(webhooks.claim(10, 20), "claimed")
        self.assertEqual(webhooks.claim(10, 20), "busy")
        webhooks.finish(10, 20, success=True)
        self.assertEqual(webhooks.claim(10, 20), "done")

    def test_failed_update_can_be_retried(self):
        self.assertEqual(webhooks.claim(10, 21), "claimed")
        webhooks.finish(10, 21, success=False)
        self.assertEqual(webhooks.claim(10, 21), "claimed")

    def test_update_ids_are_scoped_per_bot(self):
        self.assertEqual(webhooks.claim(10, 22), "claimed")
        webhooks.finish(10, 22, success=True)
        self.assertEqual(webhooks.claim(11, 22), "claimed")


if __name__ == "__main__":
    unittest.main()
