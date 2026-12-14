"""Persistent Telegram webhook de-duplication and retry state."""
from datetime import timedelta

from database.db import conn_ctx, now_str, parse_dt, utcnow


def ensure_schema():
    with conn_ctx() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS webhook_updates (
            bot_id INTEGER NOT NULL,
            update_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (bot_id, update_id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_webhook_updates_at ON webhook_updates(updated_at)")


def claim(bot_id: int, update_id: int, stale_after_seconds: int = 120) -> str:
    """Return 'claimed', 'done', or 'busy'. Failed/stale updates can be retried."""
    bot_id, update_id = int(bot_id), int(update_id)
    current = now_str()
    stale_before = (utcnow() - timedelta(seconds=stale_after_seconds)).strftime("%Y-%m-%d %H:%M:%S")
    with conn_ctx() as conn:
        inserted = conn.execute(
            """INSERT INTO webhook_updates (bot_id, update_id, status, updated_at)
               VALUES (?, ?, 'processing', ?)
               ON CONFLICT(bot_id, update_id) DO NOTHING""",
            (bot_id, update_id, current),
        )
        if inserted.rowcount:
            return "claimed"
        row = conn.execute(
            "SELECT status, updated_at FROM webhook_updates WHERE bot_id = ? AND update_id = ?",
            (bot_id, update_id),
        ).fetchone()
        if not row:
            # Defensive: another request may have cleaned the row between statements.
            return "busy"
        if row["status"] == "processed":
            return "done"
        if row["status"] == "processing":
            timestamp = parse_dt(row["updated_at"])
            if timestamp and timestamp.strftime("%Y-%m-%d %H:%M:%S") >= stale_before:
                return "busy"
        changed = conn.execute(
            """UPDATE webhook_updates SET status = 'processing', updated_at = ?
               WHERE bot_id = ? AND update_id = ? AND status != 'processed'
                 AND (status != 'processing' OR updated_at < ?)""",
            (current, bot_id, update_id, stale_before),
        )
        return "claimed" if changed.rowcount else "busy"


def finish(bot_id: int, update_id: int, *, success: bool):
    status = "processed" if success else "failed"
    with conn_ctx() as conn:
        conn.execute(
            """UPDATE webhook_updates SET status = ?, updated_at = ?
               WHERE bot_id = ? AND update_id = ?""",
            (status, now_str(), int(bot_id), int(update_id)),
        )


def prune(days: int = 7):
    cutoff = (utcnow() - timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")
    with conn_ctx() as conn:
        return conn.execute("DELETE FROM webhook_updates WHERE updated_at < ?", (cutoff,)).rowcount
