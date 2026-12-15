"""Пакеты NC и выдача оплаченных товаров (вызывается из Nexora Pay)."""
from datetime import timedelta

from database.db import (
    DT_FMT,
    conn_ctx,
    create_user,
    get_setting,
    ledger_apply,
    now_str,
    parse_dt,
    tx,
    user_exists,
    utcnow,
    vip_grant_conn,
    vip_remove_days,
    InsufficientFunds,
)


def list_packages(active_only=False):
    q = "SELECT * FROM nc_packages" + (" WHERE active = 1" if active_only else "")
    with conn_ctx() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY sort_order, id")]


def get_package(pid):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM nc_packages WHERE id = ?", (int(pid),)).fetchone()
        return dict(r) if r else None


def add_package(nc, stars):
    nc, stars = int(nc), int(stars)
    if nc <= 0 or stars <= 0 or stars > 100000:
        raise ValueError("NC и Stars должны быть положительными")
    with conn_ctx() as c:
        n = c.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM nc_packages").fetchone()["n"]
        return c.execute("INSERT INTO nc_packages (nc, stars, sort_order) VALUES (?, ?, ?)",
                         (nc, stars, n)).lastrowid


def update_package(pid, **f):
    sets, vals = [], []
    for k in ("nc", "stars", "active"):
        if f.get(k) is not None:
            if int(f[k]) < 0 or (k != "active" and int(f[k]) == 0):
                raise ValueError("Некорректное значение")
            sets.append(f"{k} = ?")
            vals.append(int(f[k]))
    if not sets:
        return False
    vals.append(int(pid))
    with conn_ctx() as c:
        return c.execute(f"UPDATE nc_packages SET {', '.join(sets)} WHERE id = ?", vals).rowcount > 0


def delete_package(pid):
    with conn_ctx() as c:
        return c.execute("DELETE FROM nc_packages WHERE id = ?", (int(pid),)).rowcount > 0


def _grant_nc_gift_vip(conn, uid, charge):
    """Скрытый бонус: за любую покупку NC пользователь получает VIP на N часов.

    Нигде в интерфейсе не анонсируется — только личное сообщение после оплаты.
    Идемпотентно: повторная выдача по тому же charge не добавляет часы.
    """
    hours = int(float(get_setting("nc_vip_bonus_hours") or 0))
    if hours <= 0:
        return 0
    try:
        conn.execute("""INSERT OR IGNORE INTO vip_grants
                        (user_id, days, source, ref, admin_id, created_at)
                        VALUES (?, 0, 'nc_bonus', ?, NULL, ?)""",
                     (int(uid), str(charge), now_str()))
    except Exception:
        return 0
    row = conn.execute("SELECT vip_until FROM users WHERE user_id = ?", (int(uid),)).fetchone()
    if row is None:
        return 0
    current = parse_dt(row["vip_until"])
    base = current if current and current > utcnow() else utcnow()
    new_until = base + timedelta(hours=hours)
    conn.execute("UPDATE users SET vip_until = ? WHERE user_id = ?",
                 (new_until.strftime(DT_FMT), int(uid)))
    return hours


def fulfill(payment):
    """Идемпотентная выдача товара по строке платежа из nexora_pay.db.

    Повторный вызов с тем же charge_id ничего не начисляет повторно
    (защита — уникальные (kind, ref) в леджере и vip_grants).
    Возвращает dict(done=bool, nc=int, vip_until=datetime|None).
    """
    uid, charge = int(payment["user_id"]), payment["charge_id"]
    kind = payment["kind"]
    if not user_exists(uid):
        create_user(uid)
    out = {"done": False, "nc": 0, "vip_until": None}
    with tx() as conn:
        if kind in ("nc", "legacy", "nc_custom"):
            nc = int(payment["nc"] or 0)
            if nc > 0 and ledger_apply(conn, uid, nc, f"Покупка NC (Stars: {payment['amount']})",
                                       "purchase", ref=charge) is not None:
                out.update(done=True, nc=nc)
                gift_hours = _grant_nc_gift_vip(conn, uid, charge)
                if gift_hours:
                    out["vip_bonus_hours"] = gift_hours
        elif kind == "vip":
            until = vip_grant_conn(conn, uid, int(payment["vip_days"] or 0), "purchase", ref=charge)
            if until:
                out.update(done=True, vip_until=until)
        elif kind == "support":
            conn.execute("""INSERT OR IGNORE INTO support_payments
                            (user_id, amount, currency, charge_id) VALUES (?, ?, 'XTR', ?)""",
                         (uid, int(payment["amount"]), charge))
            from database.donations import donation_nc
            nc = donation_nc(int(payment["amount"]))
            if nc > 0 and ledger_apply(conn, uid, nc, "Бонус за поддержку проекта",
                                       "donation", ref=charge) is not None:
                out.update(nc=nc)
            out["done"] = True
        if out["done"] or out["nc"]:
            from database.economy_ext import partner_pay_credit
            partner_pay_credit(conn, uid, int(payment["amount"]), charge,
                               bot_id=payment.get("source_bot_id"))
    return out


def reverse(payment):
    """Откат выдачи при возврате Stars. Возвращает (ok, сообщение)."""
    uid, charge, kind = int(payment["user_id"]), payment["charge_id"], payment["kind"]
    try:
        with tx() as conn:
            if kind in ("nc", "legacy", "nc_custom"):
                nc = int(payment["nc"] or 0)
                if nc and ledger_apply(conn, uid, -nc, f"Возврат покупки ({charge[:12]})",
                                       "purchase_refund", ref=charge) is None:
                    return False, "Откат уже выполнялся"
            elif kind == "support":
                per = int(get_setting("donation_nc_per_star")) * int(payment["amount"])
                if per:
                    ledger_apply(conn, uid, -min(per, conn.execute(
                        "SELECT coins FROM users WHERE user_id = ?", (uid,)).fetchone()["coins"]),
                        "Возврат доната", "donation_refund", ref=charge)
            if kind in ("nc", "legacy", "nc_custom", "vip", "support"):
                from database.economy_ext import partner_pay_reverse
                partner_pay_reverse(conn, uid, charge)
        if kind == "vip":
            vip_remove_days(uid, int(payment["vip_days"] or 0))
        return True, "ok"
    except InsufficientFunds:
        return False, "У пользователя недостаточно NC для отката покупки"
