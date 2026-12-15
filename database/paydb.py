"""База платёжного бота (nexora_pay.db).

Платёж сначала фиксируется здесь со статусом 'received' (деньги Telegram уже
получил), затем выполняется выдача товара в основной базе идемпотентно
(по charge_id), и только после этого статус становится 'fulfilled'.
Если процесс упал между шагами — при следующем запуске `unfulfilled()`
вернёт такие платежи, и выдача будет безопасно повторена.
"""
import sqlite3
from contextlib import contextmanager
from datetime import timedelta

from config import PAY_DATABASE_URL, PAY_DB_NAME
from database.db import DT_FMT, table_columns, utcnow
from database.pg_compat import connect as connect_db, is_remote


@contextmanager
def pay_conn():
    conn = connect_db(PAY_DB_NAME, url=PAY_DATABASE_URL, schema="nexora_pay")
    if not is_remote(PAY_DATABASE_URL):
        conn.execute("PRAGMA busy_timeout = 30000")
    try:
        yield conn
    finally:
        conn.close()


def _init_pay_db_unlocked():
    with pay_conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS pay_sources (
            user_id INTEGER PRIMARY KEY, bot_id INTEGER, at TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, charge_id TEXT NOT NULL UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cols = table_columns(c, "payments")
        for col, ddl in (
            ("bonus", "INTEGER DEFAULT 0"),
            ("kind", "TEXT"),                 # nc | vip | support | legacy
            ("item_id", "INTEGER"),
            ("nc", "INTEGER DEFAULT 0"),
            ("vip_days", "INTEGER DEFAULT 0"),
            ("status", "TEXT"),               # received | fulfilled | refunded | failed
            ("refunded_at", "TEXT"),
            ("note", "TEXT DEFAULT ''"),
            ("source_bot_id", "INTEGER"),     # зеркало, через которое сделана оплата (NULL — основной бот)
        ):
            if col not in cols:
                c.execute(f"ALTER TABLE payments ADD COLUMN {col} {ddl}")
        # старые платежи (до обновления) считаем выполненными
        c.execute("""UPDATE payments SET kind = 'legacy', status = 'fulfilled',
                     nc = COALESCE(bonus, 0) WHERE kind IS NULL""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pay_user ON payments(user_id, id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pay_status ON payments(status)")


def init_pay_db():
    if not is_remote(PAY_DATABASE_URL):
        return _init_pay_db_unlocked()
    lock_id = 614329806143
    lock_conn = connect_db(PAY_DB_NAME, url=PAY_DATABASE_URL, schema="nexora_pay")
    try:
        lock_conn.execute("SELECT pg_advisory_lock(?)", (lock_id,))
        try:
            return _init_pay_db_unlocked()
        finally:
            lock_conn.execute("SELECT pg_advisory_unlock(?)", (lock_id,))
    finally:
        lock_conn.close()


def set_source(user_id, bot_id):
    """Запоминает, с какого бота пользователь пришёл в Pay (None — из основного)."""
    with pay_conn() as c:
        c.execute("""INSERT INTO pay_sources (user_id, bot_id, at) VALUES (?, ?, CURRENT_TIMESTAMP)
                     ON CONFLICT(user_id) DO UPDATE SET bot_id = excluded.bot_id, at = excluded.at""",
                  (int(user_id), int(bot_id) if bot_id else None))


def get_source(user_id):
    with pay_conn() as c:
        r = c.execute("SELECT bot_id FROM pay_sources WHERE user_id = ?", (int(user_id),)).fetchone()
        return r["bot_id"] if r else None


def record_received(user_id, amount, charge_id, kind, item_id=None, nc=0, vip_days=0, source_bot_id=None):
    """Возвращает id записи, либо None если этот charge_id уже был."""
    with pay_conn() as c:
        try:
            cur = c.execute("""
                INSERT INTO payments (user_id, amount, charge_id, bonus, kind, item_id,
                                      nc, vip_days, status, source_bot_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'received', ?)
            """, (int(user_id), int(amount), charge_id, int(nc), kind, item_id,
                  int(nc), int(vip_days), int(source_bot_id) if source_bot_id else None))
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None


def set_status(charge_id, status, note=""):
    with pay_conn() as c:
        extra = ", refunded_at = CURRENT_TIMESTAMP" if status == "refunded" else ""
        c.execute(
            f"UPDATE payments SET status = ?, note = ?{extra} WHERE charge_id = ?",
            (status, str(note)[:300], charge_id),
        )


def get_payment(charge_id):
    with pay_conn() as c:
        row = c.execute(
            "SELECT * FROM payments WHERE charge_id = ?", (charge_id,)
        ).fetchone()
        return dict(row) if row else None


def list_payments(user_id=None, status=None, limit=10, offset=0):
    conds, params = [], []
    if user_id is not None:
        conds.append("user_id = ?")
        params.append(int(user_id))
    if status:
        conds.append("status = ?")
        params.append(status)
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    with pay_conn() as c:
        return [dict(r) for r in c.execute(
            f"SELECT * FROM payments {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, int(limit), int(offset)))]


def unfulfilled():
    with pay_conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM payments WHERE status = 'received' ORDER BY id")]


def revenue_by_source():
    """Сколько звёзд пришло через каждое зеркало: {bot_id: {'stars': n, 'payments': k}}."""
    try:
        with pay_conn() as c:
            rows = c.execute("""
                SELECT source_bot_id AS bot_id, COALESCE(SUM(amount), 0) AS stars, COUNT(*) AS payments
                FROM payments WHERE source_bot_id IS NOT NULL
                  AND status IN ('fulfilled', 'received')
                GROUP BY source_bot_id
            """).fetchall()
    except sqlite3.Error:
        return {}
    return {int(r["bot_id"]): {"stars": int(r["stars"] or 0), "payments": int(r["payments"] or 0)}
            for r in rows if r["bot_id"]}


def pay_stats(days=None):
    cond, params = "", ()
    if days:
        cond = "AND created_at >= ?"
        params = ((utcnow() - timedelta(days=days)).strftime(DT_FMT),)
    try:
        with pay_conn() as c:
            row = c.execute(f"""
                SELECT
                  SUM(CASE WHEN status IN ('fulfilled','received') THEN 1 ELSE 0 END) AS ok,
                  SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
                  SUM(CASE WHEN status = 'refunded' THEN 1 ELSE 0 END) AS refunded,
                  COALESCE(SUM(CASE WHEN status IN ('fulfilled','received') THEN amount END), 0) AS stars,
                  COALESCE(SUM(CASE WHEN status IN ('fulfilled','received') AND kind IN ('nc','legacy') THEN 1 END), 0) AS nc_purchases,
                  COALESCE(SUM(CASE WHEN status IN ('fulfilled','received') AND kind = 'vip' THEN 1 END), 0) AS vip_purchases,
                  COALESCE(SUM(CASE WHEN status IN ('fulfilled','received') AND kind = 'support' THEN 1 END), 0) AS donations,
                  COALESCE(SUM(CASE WHEN status IN ('fulfilled','received') AND kind = 'support' THEN amount END), 0) AS donated_stars
                FROM payments WHERE 1 = 1 {cond}
            """, params).fetchone()
        return {k: int(row[k] or 0) for k in row.keys()}
    except sqlite3.Error:
        return {k: 0 for k in ("ok", "failed", "refunded", "stars", "nc_purchases",
                               "vip_purchases", "donations", "donated_stars")}
