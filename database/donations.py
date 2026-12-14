"""Кнопки доната (сумма в ⭐ → сколько монет NC получит донатер) и курс для своей суммы.

Таблица общая для основного бота, зеркал и Nexora Pay (одна nexora.db).
Владелец меняет кнопки в GOD PANEL → «🎁 Донат-кнопки».
"""
from database.db import conn_ctx, get_setting

MAX_STARS = 100000


def list_presets(active_only=False):
    q = "SELECT * FROM donation_presets" + (" WHERE active = 1" if active_only else "")
    with conn_ctx() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY sort_order, stars")]


def get_preset(pid):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM donation_presets WHERE id = ?", (int(pid),)).fetchone()
        return dict(r) if r else None


def _check(stars, nc):
    stars, nc = int(stars), int(nc)
    if not 1 <= stars <= MAX_STARS:
        raise ValueError(f"Сумма в ⭐ от 1 до {MAX_STARS}")
    if nc < 0 or nc > 10_000_000:
        raise ValueError("Монеты от 0 до 10 000 000")
    return stars, nc


def add_preset(stars, nc):
    stars, nc = _check(stars, nc)
    with conn_ctx() as c:
        if c.execute("SELECT 1 FROM donation_presets WHERE stars = ?", (stars,)).fetchone():
            raise ValueError(f"Кнопка на {stars}⭐ уже есть")
        n = c.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM donation_presets").fetchone()["n"]
        return c.execute("INSERT INTO donation_presets (stars, nc, active, sort_order) VALUES (?, ?, 1, ?)",
                         (stars, nc, n)).lastrowid


def update_preset(pid, stars=None, nc=None, active=None):
    cur = get_preset(pid)
    if not cur:
        return False
    s = int(stars) if stars is not None else cur["stars"]
    n = int(nc) if nc is not None else cur["nc"]
    s, n = _check(s, n)
    with conn_ctx() as c:
        clash = c.execute("SELECT 1 FROM donation_presets WHERE stars = ? AND id != ?", (s, int(pid))).fetchone()
        if clash:
            raise ValueError(f"Кнопка на {s}⭐ уже есть")
        c.execute("UPDATE donation_presets SET stars = ?, nc = ?, active = ? WHERE id = ?",
                  (s, n, int(cur["active"] if active is None else active), int(pid)))
    return True


def delete_preset(pid):
    with conn_ctx() as c:
        return c.execute("DELETE FROM donation_presets WHERE id = ?", (int(pid),)).rowcount > 0


def donation_nc(stars):
    """Сколько монет получит донатер за stars ⭐: по кнопке, если она есть, иначе курс «своей суммы»."""
    stars = int(stars)
    with conn_ctx() as c:
        r = c.execute("SELECT nc FROM donation_presets WHERE stars = ? AND active = 1", (stars,)).fetchone()
    if r:
        return int(r["nc"])
    return int(stars * float(get_setting("donation_nc_per_star") or 0))
