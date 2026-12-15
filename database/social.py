"""Рейтинги, VIP за топ, поддержка, промокоды, рассылки, зеркала, аналитика."""
import sqlite3
from datetime import datetime, timedelta

from config import ADMIN_IDS
from database import paydb
from database.db import (
    DT_FMT,
    conn_ctx,
    display_name,
    get_setting,
    is_vip,
    ledger_apply,
    now_str,
    parse_dt,
    tx,
    utcnow,
    vip_grant_conn,
)

# ==================================================
# РЕЙТИНГИ
# ==================================================

TOP_CATEGORIES = ("content", "referrals", "activity", "xp", "rich")
ALL_TIME_ONLY = ("xp", "rich")
TOP_PERIODS = ("week", "month", "all")


def period_start(period, now=None):
    now = now or utcnow()
    if period == "week":
        start = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        return start
    if period == "month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def _admin_filter(column):
    ids = ",".join(str(int(i)) for i in ADMIN_IDS) or "0"
    return f"{column} NOT IN ({ids})"


def _top_query(category, since, until=None):
    """Возвращает (sql, params) с колонками uid, total."""
    s = since.strftime(DT_FMT) if since else None
    e = until.strftime(DT_FMT) if until else None

    if category == "content":
        conds = ["status = 'approved'", "owner_id IS NOT NULL", _admin_filter("owner_id")]
        params = []
        if s:
            conds.append("approved_at >= ?")
            params.append(s)
        if e:
            conds.append("approved_at < ?")
            params.append(e)
        return (f"SELECT owner_id AS uid, COUNT(*) AS total, "
                "SUM(CASE WHEN file_type='video' THEN 1 ELSE 0 END) AS videos, "
                "SUM(CASE WHEN file_type='photo' THEN 1 ELSE 0 END) AS photos, "
                f"MAX(approved_at) AS last FROM content WHERE {' AND '.join(conds)} GROUP BY owner_id "
                f"ORDER BY total DESC, last ASC", params)

    if category in ("xp", "rich"):
        col = "xp" if category == "xp" else "coins"
        return (f"SELECT user_id AS uid, {col} AS total, last_seen AS last FROM users "
                f"WHERE {col} > 0 AND {_admin_filter('user_id')} ORDER BY total DESC, last ASC", [])

    if category == "referrals":
        conds, params = [_admin_filter("referrer_id")], []
        if s:
            conds.append("created_at >= ?")
            params.append(s)
        if e:
            conds.append("created_at < ?")
            params.append(e)
        return (f"SELECT referrer_id AS uid, COUNT(*) AS total, MAX(created_at) AS last "
                f"FROM referrals WHERE {' AND '.join(conds)} GROUP BY referrer_id "
                f"ORDER BY total DESC, last ASC", params)

    # activity
    if s is None:
        return ("SELECT user_id AS uid, photos_viewed + videos_viewed AS total, "
                "last_seen AS last FROM users WHERE photos_viewed + videos_viewed > 0 "
                f"AND {_admin_filter('user_id')} ORDER BY total DESC, last ASC", [])
    conds, params = ["delivered = 1", "delivered_at >= ?", _admin_filter("user_id")], [s]
    if e:
        conds.append("delivered_at < ?")
        params.append(e)
    return (f"SELECT user_id AS uid, COUNT(*) AS total, MAX(delivered_at) AS last "
            f"FROM views_log WHERE {' AND '.join(conds)} GROUP BY user_id "
            f"ORDER BY total DESC, last ASC", params)


def get_top(category, period="all", limit=10):
    if category == "authors":      # совместимость со старыми вызовами, теперь это общий контент
        category = "content"
    if category not in TOP_CATEGORIES:
        category = "content"
    sql, params = _top_query(category, None if category in ALL_TIME_ONLY else period_start(period))
    with conn_ctx() as conn:
        rows = conn.execute(sql + " LIMIT ?", (*params, int(limit))).fetchall()
        out = []
        for i, r in enumerate(rows, 1):
            u = conn.execute(
                "SELECT first_name, username FROM users WHERE user_id = ?", (r["uid"],)
            ).fetchone()
            out.append({
                "rank": i, "uid": r["uid"], "total": r["total"],
                "name": display_name(dict(u) if u else None),
                "videos": int(r["videos"] or 0) if "videos" in r.keys() else 0,
                "photos": int(r["photos"] or 0) if "photos" in r.keys() else 0,
                "vip": is_vip(r["uid"]),
            })
        return out


def get_user_rank(user_id, category, period="all"):
    if category == "authors":
        category = "content"
    sql, params = _top_query(category, None if category in ALL_TIME_ONLY else period_start(period))
    with conn_ctx() as conn:
        rows = conn.execute(sql + " LIMIT 1000", params).fetchall()
    for i, r in enumerate(rows, 1):
        if r["uid"] == int(user_id):
            return i, r["total"]
    return None, 0


# ---------- бесплатный VIP за топ авторов ----------

def _prev_period(now, mode):
    """Возвращает (ключ, начало, конец) последнего ЗАВЕРШЁННОГО периода."""
    if mode == "month":
        end = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start = (end - timedelta(days=1)).replace(day=1)
        return start.strftime("%Y-%m"), start, end
    this_week = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    start = this_week - timedelta(days=7)
    iso = start.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}", start, this_week


_VIP_KINDS = (
    # категория, переключатель, число мест, дней VIP, префикс маркера
    ("authors", "top_vip_enabled", "top_vip_count", "top_vip_days", ""),
    ("activity", "top_vip_viewers", "top_vip_viewers_count", "top_vip_viewers_days", "v"),
)


def process_top_vip(now=None):
    """Проверяется планировщиком. Выдаёт VIP лучшим авторам и (отдельным переключателем)
    лучшим зрителям прошлого периода. Каждая выдача — ровно один раз на период."""
    now = now or utcnow()
    mode = "month" if str(get_setting("top_vip_period")).lower() == "month" else "week"
    key, start, end = _prev_period(now, mode)
    winners = []
    for category, switch, count_key, days_key, pfx in _VIP_KINDS:
        if not int(get_setting(switch) or 0):
            continue
        marker = f"top_vip{'_' + pfx if pfx else ''}:{mode}:{key}"
        count = max(0, int(get_setting(count_key)))
        days = max(0, int(get_setting(days_key)))
        with tx() as conn:
            if conn.execute("SELECT 1 FROM schema_info WHERE key = ?", (marker,)).fetchone():
                continue
            sql, params = _top_query(category, start, end)
            rows = conn.execute(sql + " LIMIT ?", (*params, count)).fetchall()
            until = end + timedelta(days=days)
            for rank, r in enumerate(rows, 1):
                if days <= 0 or until <= now:
                    continue
                u = conn.execute("SELECT vip_award_until FROM users WHERE user_id = ?",
                                 (r["uid"],)).fetchone()
                if not u:
                    continue
                cur = parse_dt(u["vip_award_until"])
                new = max(cur, until) if cur else until
                conn.execute("UPDATE users SET vip_award_until = ? WHERE user_id = ?",
                             (new.strftime(DT_FMT), r["uid"]))
                conn.execute("""INSERT OR IGNORE INTO weekly_awards (period_key, user_id, rank, days)
                                VALUES (?, ?, ?, ?)""", (f"{mode}{pfx}:{key}", r["uid"], rank, days))
                winners.append({"user_id": r["uid"], "rank": rank, "until": new, "days": days,
                                "kind": category})
            conn.execute("INSERT INTO schema_info VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (marker, now_str()))
    return winners


# ==================================================
# ПОДДЕРЖКА
# ==================================================

TICKET_STATUSES = {
    "new": "🆕 Новое",
    "in_progress": "🛠 В работе",
    "waiting_user": "⏳ Ожидает ответа пользователя",
    "solved": "✅ Решено",
    "closed": "🔒 Закрыто",
}
TICKET_CATEGORIES = {"question": "❓ Вопрос", "payment": "💳 Платёж", "bug": "🐞 Ошибка", "task": "📋 Задание", "other": "✉️ Другое"}


def create_ticket(user_id, category, text, media_type=None, file_id=None):
    category = category if category in TICKET_CATEGORIES else "other"
    subject = (text or "").strip().replace("\n", " ")[:60] or (
        "Медиа" if media_type else "Без темы")
    with tx() as conn:
        tid = conn.execute("""
            INSERT INTO support_tickets (user_id, category, status, subject, created_at, updated_at)
            VALUES (?, ?, 'new', ?, ?, ?)
        """, (int(user_id), category, subject, now_str(), now_str())).lastrowid
        conn.execute("""
            INSERT INTO support_messages (ticket_id, sender, text, media_type, file_id, created_at)
            VALUES (?, 'user', ?, ?, ?, ?)
        """, (tid, text or "", media_type, file_id, now_str()))
        return tid


def add_ticket_message(ticket_id, sender, text, admin_id=None, media_type=None, file_id=None):
    """Добавляет сообщение и пересчитывает статус. sender: user | admin."""
    with tx() as conn:
        t = conn.execute(
            "SELECT * FROM support_tickets WHERE id = ?", (int(ticket_id),)
        ).fetchone()
        if not t:
            return None
        if sender == "user" and t["status"] == "closed":
            return None
        conn.execute("""
            INSERT INTO support_messages (ticket_id, sender, admin_id, text, media_type, file_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (int(ticket_id), sender, admin_id, text or "", media_type, file_id, now_str()))
        if sender == "user":
            status = "new" if t["status"] in ("new", "solved") else "in_progress"
        else:
            status = "waiting_user"
        conn.execute(
            "UPDATE support_tickets SET status = ?, updated_at = ? WHERE id = ?",
            (status, now_str(), int(ticket_id)),
        )
        return status


def set_ticket_status(ticket_id, status):
    if status not in TICKET_STATUSES:
        return False
    with conn_ctx() as conn:
        return conn.execute(
            "UPDATE support_tickets SET status = ?, updated_at = ? WHERE id = ?",
            (status, now_str(), int(ticket_id)),
        ).rowcount > 0


def get_ticket(ticket_id):
    with conn_ctx() as conn:
        row = conn.execute("""
            SELECT t.*, u.username, u.first_name FROM support_tickets t
            LEFT JOIN users u ON u.user_id = t.user_id WHERE t.id = ?
        """, (int(ticket_id),)).fetchone()
        return dict(row) if row else None


def ticket_messages(ticket_id, limit=30):
    with conn_ctx() as conn:
        rows = conn.execute("""
            SELECT * FROM (SELECT * FROM support_messages WHERE ticket_id = ?
                           ORDER BY id DESC LIMIT ?) ORDER BY id
        """, (int(ticket_id), int(limit))).fetchall()
        return [dict(r) for r in rows]


def list_tickets(status=None, user_id=None, limit=8, offset=0):
    conds, params = [], []
    if status == "open":
        conds.append("t.status IN ('new', 'in_progress', 'waiting_user')")
    elif status:
        conds.append("t.status = ?")
        params.append(status)
    if user_id:
        conds.append("t.user_id = ?")
        params.append(int(user_id))
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(f"""
            SELECT t.*, u.username, u.first_name FROM support_tickets t
            LEFT JOIN users u ON u.user_id = t.user_id {where}
            ORDER BY t.updated_at DESC, t.id DESC LIMIT ? OFFSET ?
        """, (*params, int(limit), int(offset)))]


def ticket_counts():
    with conn_ctx() as conn:
        return {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM support_tickets GROUP BY status")}


# ==================================================
# ПРОМОКОДЫ
# ==================================================

def create_promo(code, reward_nc=0, vip_days=0, max_uses=0, expires_at=None, admin_id=None):
    code = code.strip().upper()
    if not code or len(code) > 32 or not code.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Код: латиница/цифры, до 32 символов")
    if int(reward_nc) < 0 or int(vip_days) < 0 or (int(reward_nc) == 0 and int(vip_days) == 0):
        raise ValueError("Укажи награду в NC и/или дни VIP")
    with conn_ctx() as conn:
        try:
            conn.execute("""
                INSERT INTO promocodes (code, reward_nc, vip_days, max_uses, expires_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (code, int(reward_nc), int(vip_days), int(max_uses), expires_at, admin_id))
        except sqlite3.IntegrityError:
            raise ValueError("Такой промокод уже существует")
    return code


def list_promos(limit=20, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT p.*, (SELECT COUNT(*) FROM promo_uses x WHERE x.code = p.code) AS uses
            FROM promocodes p ORDER BY p.created_at DESC LIMIT ? OFFSET ?
        """, (int(limit), int(offset)))]


def get_promo(code):
    with conn_ctx() as conn:
        row = conn.execute("""
            SELECT p.*, (SELECT COUNT(*) FROM promo_uses x WHERE x.code = p.code) AS uses
            FROM promocodes p WHERE p.code = ?""", (code.strip().upper(),)).fetchone()
        return dict(row) if row else None


def set_promo_active(code, active):
    with conn_ctx() as conn:
        return conn.execute(
            "UPDATE promocodes SET active = ? WHERE code = ?", (int(bool(active)), code)
        ).rowcount > 0


def redeem_promo(user_id, code):
    """Возвращает dict(ok, nc, vip_days) или dict(ok=False, error=...)."""
    code = (code or "").strip().upper()
    with tx() as conn:
        p = conn.execute("SELECT * FROM promocodes WHERE code = ?", (code,)).fetchone()
        if not p or not p["active"]:
            return {"ok": False, "error": "invalid"}
        if p["expires_at"] and p["expires_at"] < now_str():
            return {"ok": False, "error": "expired"}
        if p["max_uses"] > 0:
            used = conn.execute(
                "SELECT COUNT(*) AS n FROM promo_uses WHERE code = ?", (code,)
            ).fetchone()["n"]
            if used >= p["max_uses"]:
                return {"ok": False, "error": "exhausted"}
        cur = conn.execute(
            "INSERT OR IGNORE INTO promo_uses (code, user_id) VALUES (?, ?)",
            (code, int(user_id)),
        )
        if cur.rowcount != 1:
            return {"ok": False, "error": "used"}
        if p["reward_nc"] > 0:
            ledger_apply(conn, user_id, p["reward_nc"], f"Промокод {code}", "promo",
                         ref=f"{code}:{user_id}")
        if p["vip_days"] > 0:
            vip_grant_conn(conn, user_id, p["vip_days"], "promo", ref=f"{code}:{user_id}")
        return {"ok": True, "nc": p["reward_nc"], "vip_days": p["vip_days"]}


# ==================================================
# РАССЫЛКИ
# ==================================================

def broadcast_audience():
    """ID получателей: не заблокированные администрацией и не отключившие бота."""
    with conn_ctx() as conn:
        return [r["user_id"] for r in conn.execute("""
            SELECT user_id FROM users
            WHERE bot_blocked = 0
              AND user_id NOT IN (SELECT user_id FROM blocked_users)
            ORDER BY user_id""")]


def broadcast_audience_info():
    with conn_ctx() as conn:
        total = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        stopped = conn.execute(
            "SELECT COUNT(*) AS n FROM users WHERE bot_blocked = 1").fetchone()["n"]
        banned = conn.execute("SELECT COUNT(*) AS n FROM blocked_users").fetchone()["n"]
    return {"total": total, "stopped": stopped, "banned": banned,
            "reachable": len(broadcast_audience())}


def create_broadcast(admin_id, src_chat_id, src_message_id, total, button_text=None, button_url=None):
    with conn_ctx() as conn:
        return conn.execute("""
            INSERT INTO broadcasts (admin_id, status, total, src_chat_id, src_message_id,
                                    button_text, button_url, created_at)
            VALUES (?, 'running', ?, ?, ?, ?, ?, ?)
        """, (int(admin_id), int(total), int(src_chat_id), int(src_message_id),
              button_text, button_url, now_str())).lastrowid


def update_broadcast(bid, **fields):
    allowed = {"status", "sent", "failed", "blocked", "finished_at"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            vals.append(v)
    if sets:
        vals.append(int(bid))
        with conn_ctx() as conn:
            conn.execute(f"UPDATE broadcasts SET {', '.join(sets)} WHERE id = ?", vals)


def get_broadcast(bid):
    with conn_ctx() as conn:
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (int(bid),)).fetchone()
        return dict(row) if row else None


def list_broadcasts(limit=10):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM broadcasts ORDER BY id DESC LIMIT ?", (int(limit),))]


# ==================================================
# ЭКЗЕМПЛЯРЫ БОТОВ (NEXORA MIRROR)
# ==================================================

def upsert_instance(bot_id, username, role):
    with conn_ctx() as conn:
        conn.execute("""
            INSERT INTO bot_instances (bot_id, username, role, status, last_heartbeat)
            VALUES (?, ?, ?, 'online', ?)
            ON CONFLICT(bot_id) DO UPDATE SET username = excluded.username,
                role = excluded.role
        """, (int(bot_id), username, role, now_str()))


def heartbeat(bot_id, ok, error=""):
    """Возвращает (прежний_статус, новый_статус)."""
    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT status FROM bot_instances WHERE bot_id = ?", (int(bot_id),)
        ).fetchone()
        old = row["status"] if row else None
        new = "online" if ok else "offline"
        if ok:
            conn.execute("""
                UPDATE bot_instances SET status = 'online', last_heartbeat = ?,
                       last_error = '' WHERE bot_id = ?""", (now_str(), int(bot_id)))
        else:
            conn.execute("""
                UPDATE bot_instances SET status = 'offline', last_error = ?
                WHERE bot_id = ?""", (str(error)[:300], int(bot_id)))
        if old != new:
            conn.execute(
                "INSERT INTO instance_log (bot_id, event, details) VALUES (?, ?, ?)",
                (int(bot_id), new, str(error)[:300]),
            )
        return old, new


def list_instances():
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM bot_instances ORDER BY role = 'primary' DESC, bot_id")]


def set_instance_enabled(bot_id, enabled):
    with conn_ctx() as conn:
        conn.execute("UPDATE bot_instances SET enabled = ? WHERE bot_id = ?",
                     (int(bool(enabled)), int(bot_id)))


def instance_log(limit=10):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT l.*, i.username FROM instance_log l
            LEFT JOIN bot_instances i ON i.bot_id = l.bot_id
            ORDER BY l.id DESC LIMIT ?""", (int(limit),))]


# ---------- заявки на официальное зеркало ----------

def submit_mirror(user_id, bot_username, note=""):
    bot_username = bot_username.strip().lstrip("@")
    if not (4 <= len(bot_username) <= 40) or not bot_username.replace("_", "").isalnum():
        raise ValueError("Некорректный username бота")
    with tx() as conn:
        if conn.execute("""
            SELECT 1 FROM mirror_submissions
            WHERE LOWER(bot_username) = LOWER(?) AND status IN ('pending', 'approved')
        """, (bot_username,)).fetchone():
            raise ValueError("Этот бот уже подан или одобрен")
        pending = conn.execute("""
            SELECT COUNT(*) AS n FROM mirror_submissions
            WHERE user_id = ? AND status = 'pending'""", (int(user_id),)).fetchone()["n"]
        if pending >= 3:
            raise ValueError("Слишком много заявок на рассмотрении")
        return conn.execute("""
            INSERT INTO mirror_submissions (user_id, bot_username, note)
            VALUES (?, ?, ?)""", (int(user_id), bot_username, note[:300])).lastrowid


def list_mirror_submissions(status="pending", limit=10):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT * FROM mirror_submissions WHERE status = ?
            ORDER BY id DESC LIMIT ?""", (status, int(limit)))]


def review_mirror(sub_id, admin_id, approve):
    """Бонус выдаётся один раз и только после ручного одобрения администратором."""
    with tx() as conn:
        s = conn.execute(
            "SELECT * FROM mirror_submissions WHERE id = ?", (int(sub_id),)
        ).fetchone()
        if not s or s["status"] != "pending":
            return None
        reward = 0
        if approve:
            reward = max(0, int(get_setting("mirror_bonus")))
            if reward and conn.execute(
                "SELECT 1 FROM users WHERE user_id = ?", (s["user_id"],)
            ).fetchone():
                # один бонус на пользователя за всё время программы
                res = ledger_apply(conn, s["user_id"], reward,
                                   f"Бонус за официальное зеркало @{s['bot_username']}",
                                   "mirror", ref=f"user:{s['user_id']}")
                if res is None:        # бонус этому пользователю уже выдавался
                    reward = 0
            else:
                reward = 0
        conn.execute("""
            UPDATE mirror_submissions SET status = ?, reward = ?, reviewed_by = ?
            WHERE id = ?""", ("approved" if approve else "rejected", reward,
                              int(admin_id), int(sub_id)))
        return dict(s, reward=reward, approved=bool(approve))


def approved_mirrors():
    with conn_ctx() as conn:
        return [r["bot_username"] for r in conn.execute(
            "SELECT bot_username FROM mirror_submissions WHERE status = 'approved' ORDER BY id")]


# ==================================================
# ПОЛЬЗОВАТЕЛЬ ДЛЯ АДМИНА / ПРОФИЛЯ
# ==================================================

def user_overview(user_id):
    from database.content import get_user_content_stats
    with conn_ctx() as conn:
        u = conn.execute("SELECT * FROM users WHERE user_id = ?", (int(user_id),)).fetchone()
        if not u:
            return None
        refs = conn.execute(
            "SELECT COUNT(*) AS n FROM referrals WHERE referrer_id = ?", (int(user_id),)
        ).fetchone()["n"]
        invited_by = conn.execute(
            "SELECT referrer_id FROM referrals WHERE referred_id = ?", (int(user_id),)
        ).fetchone()
        tasks = conn.execute(
            "SELECT COUNT(*) AS n FROM task_completions WHERE user_id = ?", (int(user_id),)
        ).fetchone()["n"]
        banned = conn.execute(
            "SELECT * FROM blocked_users WHERE user_id = ?", (int(user_id),)
        ).fetchone()
    out = dict(u)
    out["content"] = get_user_content_stats(user_id)
    out["referrals"] = refs
    out["invited_by"] = invited_by["referrer_id"] if invited_by else None
    out["tasks_done"] = tasks
    out["banned"] = dict(banned) if banned else None
    from database.db import vip_info
    out["vip"] = vip_info(user_id)
    return out


# ==================================================
# АНАЛИТИКА
# ==================================================

def analytics(days=None):
    """Сводка. days=None — за всё время."""
    since = (utcnow() - timedelta(days=days)).strftime(DT_FMT) if days else None
    now = utcnow()
    day_ago = (now - timedelta(days=1)).strftime(DT_FMT)
    week_ago = (now - timedelta(days=7)).strftime(DT_FMT)

    def one(conn, sql, *params):
        return conn.execute(sql, params).fetchone()[0] or 0

    with conn_ctx() as c:
        cond_u = "AND registered_at >= ?" if since else ""
        pu = (since,) if since else ()
        data = {
            "users": one(c, "SELECT COUNT(*) FROM users"),
            "new_day": one(c, "SELECT COUNT(*) FROM users WHERE registered_at >= ?", day_ago),
            "new_week": one(c, "SELECT COUNT(*) FROM users WHERE registered_at >= ?", week_ago),
            "new_period": one(c, f"SELECT COUNT(*) FROM users WHERE 1=1 {cond_u}", *pu),
            "active_day": one(c, "SELECT COUNT(*) FROM users WHERE last_seen >= ?", day_ago),
            "active_week": one(c, "SELECT COUNT(*) FROM users WHERE last_seen >= ?", week_ago),
            "photos": one(c, "SELECT COUNT(*) FROM content WHERE file_type='photo' AND status != 'deleted'"),
            "videos": one(c, "SELECT COUNT(*) FROM content WHERE file_type='video' AND status != 'deleted'"),
            "approved": one(c, "SELECT COUNT(*) FROM content WHERE status='approved'"),
            "pending": one(c, "SELECT COUNT(*) FROM content WHERE status='pending'"),
            "rejected": one(c, "SELECT COUNT(*) FROM content WHERE status='rejected'"),
            "hidden": one(c, "SELECT COUNT(*) FROM content WHERE status='hidden'"),
            "views_total": one(c, "SELECT COALESCE(SUM(photos_viewed + videos_viewed), 0) FROM users"),
            "views_period": one(
                c, "SELECT COUNT(*) FROM views_log WHERE delivered = 1" + (" AND delivered_at >= ?" if since else ""),
                *pu),
            "referrals": one(c, "SELECT COUNT(*) FROM referrals" + (" WHERE created_at >= ?" if since else ""), *pu),
            "tasks_done": one(c, "SELECT COUNT(*) FROM task_completions" + (" WHERE completed_at >= ?" if since else ""), *pu),
            "vip_active": one(c, """SELECT COUNT(*) FROM users WHERE
                (vip_until IS NOT NULL AND vip_until > ?) OR
                (vip_award_until IS NOT NULL AND vip_award_until > ?)""", now_str(), now_str()),
            "coins_total": one(c, "SELECT COALESCE(SUM(coins), 0) FROM users"),
            "blocked": one(c, "SELECT COUNT(*) FROM blocked_users"),
            "bot_stopped": one(c, "SELECT COUNT(*) FROM users WHERE bot_blocked = 1"),
            "tickets_open": one(c, "SELECT COUNT(*) FROM support_tickets WHERE status IN ('new','in_progress')"),
            "submissions_pending": one(c, "SELECT COUNT(*) FROM task_submissions WHERE status='pending'"),
        }
    data["pay"] = paydb.pay_stats(days)
    return data


# ---------- правка и удаление промокодов ----------

def update_promo(code, **fields):
    allowed = {"reward_nc", "vip_days", "max_uses", "expires_at", "active"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return False
    p = get_promo(code)
    if not p:
        return False
    nc = int(sets.get("reward_nc", p["reward_nc"]))
    vd = int(sets.get("vip_days", p["vip_days"]))
    if nc < 0 or vd < 0 or (nc == 0 and vd == 0):
        raise ValueError("У промокода должна остаться награда: монеты и/или VIP")
    with conn_ctx() as conn:
        conn.execute(f"UPDATE promocodes SET {', '.join(k + ' = ?' for k in sets)} WHERE code = ?",
                     (*sets.values(), p["code"]))
    return True


def delete_promo(code):
    """Удаляет промокод вместе с отметками использования (выданные награды остаются)."""
    with conn_ctx() as conn:
        conn.execute("DELETE FROM promo_uses WHERE code = ?", (code.upper(),))
        return conn.execute("DELETE FROM promocodes WHERE code = ?", (code.upper(),)).rowcount > 0


def promo_users(code, limit=15):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT u.user_id, u.first_name, u.username FROM promo_uses x
            LEFT JOIN users u ON u.user_id = x.user_id WHERE x.code = ? LIMIT ?""",
                                              (code.upper(), int(limit)))]
