"""SQLite: пользователи, лимиты по дням, история диалога, платежи, настройки."""
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

import config
from database.pg_compat import connect as connect_db, is_remote

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, lang TEXT, model TEXT DEFAULT 'auto',
  mode TEXT DEFAULT 'assistant', reply_lang TEXT DEFAULT 'auto', banned INTEGER DEFAULT 0, ref_by INTEGER,
  bonus INTEGER DEFAULT 0, tier TEXT, tier_until TEXT, username TEXT, name TEXT, created TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS usage(user_id INTEGER, day TEXT, kind TEXT, n INTEGER DEFAULT 0, PRIMARY KEY(user_id, day, kind));
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, role TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS ix_hist ON history(user_id, id);
CREATE TABLE IF NOT EXISTS payments(charge_id TEXT PRIMARY KEY, user_id INTEGER, stars INTEGER, tier TEXT,
  days INTEGER, ts TEXT, status TEXT DEFAULT 'paid');
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
"""


def utc():
    return datetime.utcnow()


def day():
    return utc().strftime("%Y-%m-%d")


@contextmanager
def conn():
    c = connect_db(config.DB_PATH, url=config.AI_DATABASE_URL, schema="nexora_ai")
    if not is_remote(config.AI_DATABASE_URL):
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=30000")
    try:
        yield c
    finally:
        c.close()


def init():
    with conn() as c:
        lock_id = 614329806144
        remote = is_remote(config.AI_DATABASE_URL)
        if remote:
            c.execute("SELECT pg_advisory_lock(?)", (lock_id,))
        try:
            c.executescript(_SCHEMA)
        finally:
            if remote:
                c.execute("SELECT pg_advisory_unlock(?)", (lock_id,))


def setting(k, default=None):
    with conn() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def set_setting(k, v):
    with conn() as c:
        c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def user(uid, create_with=None):
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        if r:
            c.execute("UPDATE users SET last_seen=? WHERE user_id=?", (utc().isoformat(timespec="seconds"), uid))
            return dict(r)
        if create_with is None:
            return None
        now = utc().isoformat(timespec="seconds")
        c.execute("INSERT INTO users(user_id,lang,username,name,created,last_seen) VALUES(?,?,?,?,?,?)",
                  (uid, create_with.get("lang"), create_with.get("username"), create_with.get("name"), now, now))
        return dict(c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone())


def update(uid, **kw):
    if not kw:
        return
    with conn() as c:
        c.execute(f"UPDATE users SET {', '.join(k + '=?' for k in kw)} WHERE user_id=?", (*kw.values(), uid))


def active_tier(u):
    """Текущий тариф: 'plus' / 'pro' / 'free'. Истёкший — free."""
    if u.get("tier") and u.get("tier_until"):
        try:
            if datetime.fromisoformat(u["tier_until"]) > utc():
                return u["tier"]
        except ValueError:
            pass
    return "free"


def used(uid, kind):
    with conn() as c:
        r = c.execute("SELECT n FROM usage WHERE user_id=? AND day=? AND kind=?", (uid, day(), kind)).fetchone()
    return r["n"] if r else 0


def add_usage(uid, kind, n=1):
    with conn() as c:
        c.execute("INSERT INTO usage(user_id,day,kind,n) VALUES(?,?,?,?) ON CONFLICT(user_id,day,kind) DO UPDATE SET n=n+?",
                  (uid, day(), kind, n, n))


def give_back(uid, kind):
    with conn() as c:
        c.execute("UPDATE usage SET n=MAX(0,n-1) WHERE user_id=? AND day=? AND kind=?", (uid, day(), kind))


def push_history(uid, role, text, keep):
    with conn() as c:
        c.execute("INSERT INTO history(user_id,role,text) VALUES(?,?,?)", (uid, role, text[:6000]))
        c.execute("DELETE FROM history WHERE user_id=? AND id NOT IN "
                  "(SELECT id FROM history WHERE user_id=? ORDER BY id DESC LIMIT ?)", (uid, uid, keep * 2))


def history(uid):
    with conn() as c:
        rows = c.execute("SELECT role,text FROM history WHERE user_id=? ORDER BY id", (uid,)).fetchall()
    return [(r["role"], r["text"]) for r in rows]


def clear_history(uid):
    with conn() as c:
        c.execute("DELETE FROM history WHERE user_id=?", (uid,))


def grant(uid, tier, days):
    """Продлевает тариф (если тариф тот же — прибавляет к остатку, если другой — начинает заново)."""
    u = user(uid) or {}
    base = utc()
    if active_tier(u) == tier and u.get("tier_until"):
        base = max(base, datetime.fromisoformat(u["tier_until"]))
    until = (base + timedelta(days=days)).isoformat(timespec="seconds")
    update(uid, tier=tier, tier_until=until)
    return until


def add_payment(charge_id, uid, stars, tier, days):
    """True, если платёж записан впервые (защита от двойного зачисления)."""
    with conn() as c:
        try:
            c.execute("INSERT INTO payments(charge_id,user_id,stars,tier,days,ts) VALUES(?,?,?,?,?,?)",
                      (charge_id, uid, stars, tier, days, utc().isoformat(timespec="seconds")))
            return True
        except sqlite3.IntegrityError:
            return False


def payment(charge_id):
    with conn() as c:
        r = c.execute("SELECT * FROM payments WHERE charge_id=?", (charge_id,)).fetchone()
    return dict(r) if r else None


def mark_refunded(charge_id):
    with conn() as c:
        c.execute("UPDATE payments SET status='refunded' WHERE charge_id=?", (charge_id,))


def stats():
    with conn() as c:
        total = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        today = c.execute("SELECT COUNT(DISTINCT user_id) n FROM usage WHERE day=?", (day(),)).fetchone()["n"]
        reqs = c.execute("SELECT COALESCE(SUM(n),0) n FROM usage WHERE day=?", (day(),)).fetchone()["n"]
        paid = c.execute("SELECT COUNT(*) n, COALESCE(SUM(stars),0) s FROM payments WHERE status='paid'").fetchone()
        subs = c.execute("SELECT COUNT(*) n FROM users WHERE tier_until > ?", (utc().isoformat(),)).fetchone()["n"]
    return {"users": total, "active_today": today, "requests_today": reqs, "payments": paid["n"],
            "stars": paid["s"], "subs": subs}


def audience():
    with conn() as c:
        return [r["user_id"] for r in c.execute("SELECT user_id FROM users WHERE banned=0")]
