import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.pg_compat import Connection, translate_sql


class PostgresCompatibilityTests(unittest.TestCase):
    def test_qmarks_are_not_replaced_inside_strings_or_comments(self):
        sql, _ = translate_sql("SELECT '?' AS literal, value FROM items WHERE id = ? -- ?\nAND note = '?' /* ? */")
        self.assertIn("'?' AS literal", sql)
        self.assertIn("id = %s", sql)
        self.assertIn("-- ?", sql)
        self.assertIn("note = '?'", sql)
        self.assertIn("/* ? */", sql)

    def test_insert_ignore_and_auto_id(self):
        sql, returning = translate_sql("INSERT OR IGNORE INTO payments (charge_id) VALUES (?)")
        self.assertEqual(sql, "INSERT INTO payments (charge_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id")
        self.assertTrue(returning)

    def test_returning_row_is_buffered_for_lastrowid_and_fetchone(self):
        class FakeCursor:
            description = (("id",),)
            rowcount = 1

            def __init__(self):
                self.pending = (42,)

            def fetchone(self):
                row, self.pending = self.pending, None
                return row

        class FakeRaw:
            def execute(self, sql, parameters):
                self.sql = sql
                self.parameters = parameters
                return FakeCursor()

        raw = FakeRaw()
        cursor = Connection(raw, None).execute("INSERT INTO game_rounds (user_id) VALUES (?)", (7,))
        self.assertEqual(raw.sql, "INSERT INTO game_rounds (user_id) VALUES (%s) RETURNING id")
        self.assertEqual(raw.parameters, (7,))
        self.assertEqual(cursor.lastrowid, 42)
        self.assertEqual(cursor.fetchone()["id"], 42)
        self.assertIsNone(cursor.fetchone())

    def test_regular_auto_id_insert_gets_returning(self):
        sql, returning = translate_sql("INSERT INTO game_rounds (user_id) VALUES (?)")
        self.assertEqual(sql, "INSERT INTO game_rounds (user_id) VALUES (%s) RETURNING id")
        self.assertTrue(returning)

    def test_ddl_converts_sqlite_integer_autoincrement(self):
        sql, returning = translate_sql(
            "CREATE TABLE example (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        self.assertIn("id BIGSERIAL PRIMARY KEY", sql)
        self.assertIn("user_id BIGINT NOT NULL", sql)
        self.assertIn("created TEXT DEFAULT (to_char(timezone('UTC', CURRENT_TIMESTAMP), 'YYYY-MM-DD HH24:MI:SS'))", sql)
        self.assertFalse(returning)

    def test_scalar_max_and_begin_immediate(self):
        sql, _ = translate_sql("BEGIN IMMEDIATE")
        self.assertEqual(sql, "BEGIN")
        sql, _ = translate_sql("UPDATE usage SET n=MAX(0,n-1) WHERE user_id=?")
        self.assertEqual(sql, "UPDATE usage SET n=GREATEST(0,n-1) WHERE user_id=%s")

    def test_case_insensitive_collation_is_removed(self):
        sql, _ = translate_sql("SELECT * FROM users WHERE name = ? COLLATE NOCASE")
        self.assertEqual(sql, "SELECT * FROM users WHERE name = %s")

    def test_unsupported_replace_fails_closed(self):
        with self.assertRaises(Exception):
            translate_sql("INSERT OR REPLACE INTO users VALUES (?, ?)")

    def test_all_autoincrement_tables_have_returning_columns(self):
        for table, column in {
            "content": "id", "dynamic_tasks": "task_id", "friend_goals": "id",
            "app_events": "id", "support_messages": "id", "history": "id",
        }.items():
            with self.subTest(table=table):
                sql, returning = translate_sql(f"INSERT INTO {table} (value) VALUES (?)")
                self.assertTrue(returning)
                self.assertTrue(sql.endswith(f"RETURNING {column}"))

    def test_timestamp_columns_keep_iso_text_contract(self):
        sql, _ = translate_sql(
            "CREATE TABLE payments (created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        timestamp_expr = "(to_char(timezone('UTC', CURRENT_TIMESTAMP), 'YYYY-MM-DD HH24:MI:SS'))"
        self.assertIn(f"created_at TEXT DEFAULT {timestamp_expr}", sql)
        sql, _ = translate_sql("UPDATE payments SET created_at = CURRENT_TIMESTAMP")
        self.assertEqual(sql, f"UPDATE payments SET created_at = {timestamp_expr}")

    def test_timestamp_rewrite_does_not_touch_literals_or_comments(self):
        sql, _ = translate_sql(
            "INSERT INTO notes (body) VALUES ('TIMESTAMP CURRENT_TIMESTAMP ?') -- CURRENT_TIMESTAMP ?"
        )
        self.assertEqual(
            sql,
            "INSERT INTO notes (body) VALUES ('TIMESTAMP CURRENT_TIMESTAMP ?') -- CURRENT_TIMESTAMP ?",
        )


if __name__ == "__main__":
    unittest.main()
