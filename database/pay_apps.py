"""Универсальный Nexora Pay: платежи для ЛЮБЫХ ботов (приложений).

Приложение (app) = чужой бот с ключом, секретом и webhook. Товары приложения хранятся здесь.
Покупатель оплачивает в Nexora Pay, а приложению уходит подписанный webhook (HMAC-SHA256).
События лежат в очереди app_events и доставляются повторно, пока приложение не ответит 2xx.
"""
import hashlib
import hmac
import json
import re
import secrets

from database.db import now_str
from database.paydb import pay_conn

KEY_RE = re.compile(r"^[a-z0-9]{2,16}$")
ITEM_RE = re.compile(r"^[a-z0-9]{1,16}$")


def ensure_schema():
    with pay_conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS pay_apps (
            app_key TEXT PRIMARY KEY, title TEXT NOT NULL, secret TEXT NOT NULL,
            webhook_url TEXT DEFAULT '', owner_id INTEGER, active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS pay_app_items (
            app_key TEXT NOT NULL, item_id TEXT NOT NULL, title TEXT NOT NULL,
            stars INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (app_key, item_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS app_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, app_key TEXT NOT NULL,
            charge_id TEXT NOT NULL, event TEXT NOT NULL, body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT DEFAULT '', created_at TEXT, delivered_at TEXT,
            UNIQUE (charge_id, event))""")


def create_app(key, title, owner_id, webhook_url=""):
    key = key.lower()
    if not KEY_RE.match(key):
        raise ValueError("ключ: 2–16 символов a-z и цифры")
    secret = secrets.token_hex(24)
    with pay_conn() as c:
        if c.execute("SELECT 1 FROM pay_apps WHERE app_key = ?", (key,)).fetchone():
            raise ValueError("такой ключ уже есть")
        c.execute("INSERT INTO pay_apps (app_key, title, secret, webhook_url, owner_id, created_at) "
                  "VALUES (?,?,?,?,?,?)", (key, title[:60], secret, webhook_url, int(owner_id), now_str()))
    return secret


def get_app(key):
    with pay_conn() as c:
        r = c.execute("SELECT * FROM pay_apps WHERE app_key = ?", (str(key).lower(),)).fetchone()
        return dict(r) if r else None


def list_apps():
    with pay_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM pay_apps ORDER BY created_at")]


def update_app(key, **f):
    allowed = {"title", "webhook_url", "active"}
    f = {k: v for k, v in f.items() if k in allowed}
    if not f:
        return
    with pay_conn() as c:
        c.execute(f"UPDATE pay_apps SET {', '.join(k + ' = ?' for k in f)} WHERE app_key = ?",
                  (*f.values(), key.lower()))


def rotate_secret(key):
    s = secrets.token_hex(24)
    with pay_conn() as c:
        c.execute("UPDATE pay_apps SET secret = ? WHERE app_key = ?", (s, key.lower()))
    return s


def delete_app(key):
    with pay_conn() as c:
        c.execute("DELETE FROM pay_app_items WHERE app_key = ?", (key.lower(),))
        c.execute("DELETE FROM pay_apps WHERE app_key = ?", (key.lower(),))


def set_item(key, item_id, title, stars):
    item_id = item_id.lower()
    if not ITEM_RE.match(item_id):
        raise ValueError("id товара: 1–16 символов a-z и цифры")
    if not 1 <= int(stars) <= 100000:
        raise ValueError("цена: 1–100000 ⭐")
    with pay_conn() as c:
        c.execute("""INSERT INTO pay_app_items (app_key, item_id, title, stars) VALUES (?,?,?,?)
                     ON CONFLICT(app_key, item_id) DO UPDATE SET title = excluded.title,
                     stars = excluded.stars, active = 1""", (key.lower(), item_id, title[:60], int(stars)))


def get_item(key, item_id):
    with pay_conn() as c:
        r = c.execute("SELECT * FROM pay_app_items WHERE app_key = ? AND item_id = ?",
                      (key.lower(), item_id.lower())).fetchone()
        return dict(r) if r else None


def list_items(key):
    with pay_conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM pay_app_items WHERE app_key = ? ORDER BY item_id", (key.lower(),))]


def delete_item(key, item_id):
    with pay_conn() as c:
        c.execute("DELETE FROM pay_app_items WHERE app_key = ? AND item_id = ?",
                  (key.lower(), item_id.lower()))


def sign(secret, body: bytes):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def enqueue(key, charge_id, event, user_id, item_id, stars):
    body = json.dumps({"event": event, "app": key, "item": item_id, "user_id": int(user_id),
                       "stars": int(stars), "charge_id": charge_id, "ts": now_str()},
                      ensure_ascii=False, separators=(",", ":"))
    with pay_conn() as c:
        c.execute("INSERT OR IGNORE INTO app_events (app_key, charge_id, event, body, created_at) "
                  "VALUES (?,?,?,?,?)", (key, charge_id, event, body, now_str()))


def pending_events(limit=20):
    with pay_conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM app_events WHERE status = 'pending' AND attempts < 30 ORDER BY id LIMIT ?",
            (limit,))]


def mark_event(event_id, ok, error=""):
    with pay_conn() as c:
        c.execute("UPDATE app_events SET attempts = attempts + 1, status = ?, last_error = ?, "
                  "delivered_at = CASE WHEN ? THEN ? ELSE delivered_at END WHERE id = ?",
                  ("delivered" if ok else "pending", error[:200], 1 if ok else 0, now_str(), event_id))


def app_stats(key):
    with pay_conn() as c:
        r = c.execute("""SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments
                         WHERE kind = 'app' AND item_id LIKE ? AND status IN ('fulfilled','received')""",
                      (f"{key.lower()}:%",)).fetchone()
        p = c.execute("SELECT COUNT(*) n FROM app_events WHERE app_key = ? AND status = 'pending'",
                      (key.lower(),)).fetchone()
        return {"payments": r["n"], "stars": r["s"], "pending_events": p["n"]}
