"""Подарки NC между пользователями и личные настройки (отключение рассылок)."""
from datetime import timedelta

from database.db import (InsufficientFunds, conn_ctx, get_setting, get_user, ledger_apply, now_str,
                         parse_dt, tx, utcnow, is_user_blocked)


def ensure_schema():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS user_gifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, from_id INTEGER NOT NULL, to_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, fee INTEGER NOT NULL DEFAULT 0, day TEXT, created_at TEXT)""")
        c.execute("CREATE TABLE IF NOT EXISTS user_prefs (user_id INTEGER PRIMARY KEY, notify INTEGER NOT NULL DEFAULT 1)")


def notify_on(uid):
    with conn_ctx() as c:
        r = c.execute("SELECT notify FROM user_prefs WHERE user_id = ?", (int(uid),)).fetchone()
    return True if r is None else bool(r["notify"])


def set_notify(uid, on):
    with conn_ctx() as c:
        c.execute("INSERT INTO user_prefs (user_id, notify) VALUES (?, ?) "
                  "ON CONFLICT(user_id) DO UPDATE SET notify = excluded.notify", (int(uid), 1 if on else 0))


def sent_today(uid):
    day = utcnow().strftime("%Y-%m-%d")
    with conn_ctx() as c:
        return c.execute("SELECT COALESCE(SUM(amount),0) FROM user_gifts WHERE from_id=? AND day=?",
                         (int(uid), day)).fetchone()[0]


def fee_for(amount):
    return int(amount * max(0, min(90, int(get_setting("gift_fee_pct") or 0))) / 100)


def check(sender, receiver, amount):
    """→ None если можно, иначе текст причины (по-русски; короткий)."""
    mn = max(1, int(get_setting("gift_min") or 1))
    s, r = get_user(sender), get_user(receiver)
    if not r or int(sender) == int(receiver):
        return "Получатель не найден — он должен был запустить бота."
    if is_user_blocked(receiver):
        return "Этому пользователю нельзя отправить подарок."
    if amount < mn:
        return f"Минимальная сумма — {mn} NC."
    reg = parse_dt(s.get("registered_at")) if s.get("registered_at") else None
    need = int(get_setting("gift_min_days") or 0)
    if need and reg and (utcnow() - reg) < timedelta(days=need):
        return f"Подарки доступны аккаунтам старше {need} дн."
    cap = int(get_setting("gift_daily_cap") or 0)
    if cap and sent_today(sender) + amount > cap:
        return f"Лимит подарков в сутки — {cap} NC (осталось {max(0, cap - sent_today(sender))})."
    if s["coins"] < amount:
        return "Не хватает NC на балансе."
    return None


def send(sender, receiver, amount):
    """Атомарный перевод. Комиссия сгорает. → (получатель получил, комиссия)."""
    fee = fee_for(amount)
    got = amount - fee
    day = utcnow().strftime("%Y-%m-%d")
    with tx() as conn:
        cur = conn.execute("INSERT INTO user_gifts (from_id,to_id,amount,fee,day,created_at) VALUES (?,?,?,?,?,?)",
                           (int(sender), int(receiver), amount, fee, day, now_str()))
        gid = cur.lastrowid
        ledger_apply(conn, sender, -amount, f"Подарок для {receiver}", "gift_out", ref=f"gift:{gid}")
        if got > 0:
            ledger_apply(conn, receiver, got, f"Подарок от {sender}", "gift_in", ref=f"gift:{gid}")
    return got, fee
