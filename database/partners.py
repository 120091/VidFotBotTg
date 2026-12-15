"""«Мои боты»: партнёрские боты пользователей (клоны NEXORA на общей базе и общем хранилище)."""
from database.db import conn_ctx, now_str, tx


def add_bot(bot_id, owner_id, username, token):
    with tx() as c:
        other = c.execute("SELECT 1 FROM partner_bots WHERE owner_id = ? AND bot_id != ? AND status != 'deleted'",
                          (int(owner_id), int(bot_id))).fetchone()
        if other:
            return False
        # новое зеркало ждёт подключения к группе модерации (статус pending)
        c.execute("""INSERT INTO partner_bots (bot_id, owner_id, username, token, status, created_at)
                     VALUES (?,?,?,?, 'pending', ?)
                     ON CONFLICT(bot_id) DO UPDATE SET token = excluded.token,
                     username = excluded.username, status = 'pending'
                     WHERE partner_bots.owner_id = excluded.owner_id""",
                  (int(bot_id), int(owner_id), username, token, now_str()))
        ok = c.execute("SELECT owner_id FROM partner_bots WHERE bot_id = ?", (int(bot_id),)).fetchone()["owner_id"] == int(owner_id)
        if ok:   # разовый бонус за первое зеркало: повторное создание/удаление его не повторяет
            from database.db import ledger_apply, get_setting
            bonus = int(float(get_setting("partner_create_bonus") or 0))
            if bonus > 0 and c.execute("SELECT 1 FROM users WHERE user_id = ?", (int(owner_id),)).fetchone():
                ledger_apply(c, owner_id, bonus, "Бонус за своё зеркало", "partner_create", ref=f"pcb:{int(owner_id)}")
        return ok


def get_bot(bot_id):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM partner_bots WHERE bot_id = ?", (int(bot_id),)).fetchone()
        return dict(r) if r else None


def list_bots(owner_id=None, status=None):
    q, p = "SELECT * FROM partner_bots WHERE status != 'deleted'", []
    if owner_id is not None:
        q += " AND owner_id = ?"
        p.append(int(owner_id))
    if status:
        q += " AND status = ?"
        p.append(status)
    with conn_ctx() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY created_at", p)]


def set_username(bot_id, username):
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET username = ? WHERE bot_id = ?", (username, int(bot_id)))


def set_status(bot_id, status, error=""):
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET status = ?, last_error = ? WHERE bot_id = ?",
                  (status, error[:200], int(bot_id)))


def stats(bot_id):
    with conn_ctx() as c:
        users = c.execute("SELECT COUNT(*) n FROM users WHERE origin_bot_id = ?", (int(bot_id),)).fetchone()["n"]
        views = c.execute("""SELECT COUNT(*) n FROM views_log v JOIN users u ON u.user_id = v.user_id
                             WHERE u.origin_bot_id = ? AND v.delivered = 1""", (int(bot_id),)).fetchone()["n"]
        owner = c.execute("SELECT owner_id FROM partner_bots WHERE bot_id = ?", (int(bot_id),)).fetchone()
        earned = c.execute("""SELECT COALESCE(SUM(amount),0) n FROM economy_transactions
                              WHERE user_id = ? AND kind IN ('partner_bonus','partner_pay','partner_pay_refund')""",
                           (owner["owner_id"] if owner else 0,)).fetchone()["n"]
        banned = c.execute("SELECT COUNT(*) n FROM partner_blacklist WHERE bot_id = ?", (int(bot_id),)).fetchone()["n"]
    return {"users": users, "views": views, "earned": earned, "banned": banned}


def blacklisted(bot_id, user_id):
    with conn_ctx() as c:
        return bool(c.execute("SELECT 1 FROM partner_blacklist WHERE bot_id = ? AND user_id = ?",
                              (int(bot_id), int(user_id))).fetchone())


def blacklist(bot_id, user_id, on=True):
    with conn_ctx() as c:
        if on:
            c.execute("INSERT OR IGNORE INTO partner_blacklist VALUES (?,?)", (int(bot_id), int(user_id)))
        else:
            c.execute("DELETE FROM partner_blacklist WHERE bot_id = ? AND user_id = ?", (int(bot_id), int(user_id)))


def blacklist_list(bot_id, limit=30):
    with conn_ctx() as c:
        return [r["user_id"] for r in c.execute(
            "SELECT user_id FROM partner_blacklist WHERE bot_id = ? LIMIT ?", (int(bot_id), limit))]


def audience(bot_id):
    with conn_ctx() as c:
        return [r["user_id"] for r in c.execute(
            """SELECT user_id FROM users WHERE origin_bot_id = ? AND bot_blocked = 0
               AND user_id NOT IN (SELECT user_id FROM partner_blacklist WHERE bot_id = ?)""",
            (int(bot_id), int(bot_id)))]


def cached_file(bot_id, content_id):
    with conn_ctx() as c:
        r = c.execute("SELECT file_id FROM partner_file_cache WHERE bot_id = ? AND content_id = ?",
                      (int(bot_id), int(content_id))).fetchone()
        return r["file_id"] if r else None


def cache_file(bot_id, content_id, file_id):
    with conn_ctx() as c:
        c.execute("INSERT INTO partner_file_cache VALUES (?,?,?) ON CONFLICT(bot_id, content_id) DO UPDATE SET file_id = excluded.file_id",
                  (int(bot_id), int(content_id), file_id))


def set_in_group(bot_id, flag):
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET in_group = ? WHERE bot_id = ?", (1 if flag else 0, int(bot_id)))


def clear_file_cache(bot_id):
    """Удаляет только производный кэш file_id зеркала, не сами материалы."""
    with conn_ctx() as c:
        c.execute("DELETE FROM partner_file_cache WHERE bot_id = ?", (int(bot_id),))


def wipe(bot_id):
    """Полное отключение: бот перестаёт работать, токен стирается из базы."""
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET status = 'deleted', token = '', in_group = 0 WHERE bot_id = ?",
                  (int(bot_id),))
    with conn_ctx() as c:
        c.execute("DELETE FROM partner_file_cache WHERE bot_id = ?", (int(bot_id),))


def list_all_admin():
    with conn_ctx() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM partner_bots WHERE status != 'deleted' ORDER BY created_at DESC")]


def heartbeat(bot_id):
    from database.db import now_str
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET last_poll = ?, last_error = NULL WHERE bot_id = ?", (now_str(), int(bot_id)))


def tier(bot_id):
    """Уровень зеркала по числу пользователей: (название, множитель дохода)."""
    with conn_ctx() as c:
        n = c.execute("SELECT COUNT(*) n FROM users WHERE origin_bot_id = ?", (int(bot_id),)).fetchone()["n"]
    for need, name, mult in ((500, "💎 Платина", 2.0), (150, "🥇 Золото", 1.5), (30, "🥈 Серебро", 1.25)):
        if n >= need:
            return name, mult
    return "🥉 Старт", 1.0


def pay_active_daily(day):
    """Раз в сутки: владельцу NC за уникальных активных пользователей его зеркала (антиабуз: не сам владелец,
    регистрация не сегодня, дневной потолок). Идемпотентно по (бот, день)."""
    from database.db import ledger_apply, get_setting
    per = float(get_setting("partner_active_nc") or 0)
    cap = int(float(get_setting("partner_daily_cap") or 0))
    if per <= 0:
        return 0
    paid = 0
    with tx() as c:
        for b in [dict(r) for r in c.execute("SELECT bot_id, owner_id FROM partner_bots WHERE status = 'active'")]:
            n = c.execute("""SELECT COUNT(*) n FROM users WHERE origin_bot_id = ? AND user_id != ?
                             AND substr(last_seen,1,10) = ? AND substr(registered_at,1,10) < ?
                             AND bot_blocked = 0""", (b["bot_id"], b["owner_id"], day, day)).fetchone()["n"]
            if n <= 0:
                continue
            mult = tier(b["bot_id"])[1]
            nc = max(1, round(n * per * mult))
            nc = min(nc, cap) if cap > 0 else nc
            if nc > 0 and ledger_apply(c, b["owner_id"], nc, f"Актив в зеркале: {n} чел.", "partner_active",
                                       ref=f"pa:{b['bot_id']}:{day}") is not None:
                paid += nc
    return paid


# ---------- подключение зеркала к группе (pending -> active) ----------
def activate(bot_id):
    """Переводит зеркало из pending в active. True — если переключили сейчас."""
    with conn_ctx() as c:
        return c.execute("UPDATE partner_bots SET status = 'active' WHERE bot_id = ? AND status = 'pending'",
                         (int(bot_id),)).rowcount == 1


def pending_bots():
    with conn_ctx() as c:
        return [dict(r) for r in c.execute("SELECT * FROM partner_bots WHERE status = 'pending'")]


def greet_once(bot_id, user_id, message_id=None):
    """Пользователь получил «Загрузка контента». True — если это первое сообщение от него."""
    with tx() as c:
        cur = c.execute("INSERT OR IGNORE INTO partner_greeted (bot_id, user_id, message_id) VALUES (?,?,?)",
                        (int(bot_id), int(user_id), message_id))
        return cur.rowcount == 1


def greeted(bot_id):
    with conn_ctx() as c:
        return [dict(r) for r in c.execute("SELECT * FROM partner_greeted WHERE bot_id = ?", (int(bot_id),))]


def clear_greeted(bot_id):
    with tx() as c:
        c.execute("DELETE FROM partner_greeted WHERE bot_id = ?", (int(bot_id),))


def set_greeting_msg(bot_id, user_id, message_id):
    with tx() as c:
        c.execute("UPDATE partner_greeted SET message_id = ? WHERE bot_id = ? AND user_id = ?",
                  (int(message_id), int(bot_id), int(user_id)))
