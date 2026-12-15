"""Расширения экономики: события-множители, XP и уровни, цели по друзьям.

Правило пересечения событий: по каждому множителю берётся МАКСИМУМ среди всех
действующих событий (они не складываются и не перемножаются).
"""
import math

from database.db import conn_ctx, get_setting, ledger_apply, now_str, scale, table_columns

EVENT_COLS = {
    "mult_photo": "REAL DEFAULT 1",      # награда автору за фото
    "mult_video": "REAL DEFAULT 1",      # награда автору за видео
    "mult_task": "REAL DEFAULT 1",       # награда за задания
    "mult_xp": "REAL DEFAULT 1",         # опыт
    "view_discount": "INTEGER DEFAULT 0",  # скидка на просмотр, %
    "bonus_nc": "INTEGER DEFAULT 0",     # бонус каждому, кто стал активен в событии (один раз)
}

DEFAULT_GOALS = [(1, 25), (3, 50), (5, 100), (10, 250)]


def ensure_schema():
    from database import autopost as _ap
    _ap.ensure_schema()
    from database import streaks as _st
    _st.ensure_schema()
    from database import favs as _fv
    _fv.ensure_schema()
    from database import gifts as _gf
    _gf.ensure_schema()
    from database import games as _gm
    _gm.ensure_schema()
    with conn_ctx() as c:
        def add(table, col, decl):
            cols = table_columns(c, table)
            if col not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        add("users", "xp", "INTEGER NOT NULL DEFAULT 0")
        for col, decl in EVENT_COLS.items():
            add("nexora_events", col, decl)
        c.execute("""CREATE TABLE IF NOT EXISTS event_bonus_claims (
            event_id INTEGER, user_id INTEGER, claimed_at TEXT,
            PRIMARY KEY (event_id, user_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS partner_bots (
            bot_id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, username TEXT,
            token TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT, last_mailing TEXT, last_error TEXT DEFAULT '')""")
        add("partner_bots", "in_group", "INTEGER NOT NULL DEFAULT 0")
        add("partner_bots", "last_poll", "TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS partner_blacklist (
            bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (bot_id, user_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS partner_greeted (
            bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, message_id INTEGER,
            PRIMARY KEY (bot_id, user_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS bot_ui_state (
            bot_id INTEGER NOT NULL, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
            message_id INTEGER NOT NULL, updated_at TEXT,
            PRIMARY KEY (bot_id, user_id, kind))""")
        c.execute("""CREATE TABLE IF NOT EXISTS partner_file_cache (
            bot_id INTEGER NOT NULL, content_id INTEGER NOT NULL, file_id TEXT NOT NULL,
            PRIMARY KEY (bot_id, content_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS daily_bonus (
            user_id INTEGER PRIMARY KEY, last_day TEXT, streak INTEGER NOT NULL DEFAULT 0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS friend_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, friends INTEGER NOT NULL,
            reward INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1)""")
        c.execute("""CREATE TABLE IF NOT EXISTS friend_goal_awards (
            user_id INTEGER, goal_id INTEGER, amount INTEGER, awarded_at TEXT,
            PRIMARY KEY (user_id, goal_id))""")
        if c.execute("SELECT COUNT(*) n FROM schema_info WHERE key = 'proof_task_seeded'").fetchone()["n"] == 0:
            # задание «распространение»: выключено, админ включает кнопкой в «Заданиях»
            c.execute("""INSERT INTO dynamic_tasks (title, task_type, reward, description, check_mode, max_completions, active)
                         VALUES (?, 'proof', 20, ?, 'member', 0, 0)""",
                      ("📣 Расскажи о боте",
                       "Опубликуй ссылку на бота или свою реферальную ссылку в чате/канале/соцсети и пришли "
                       "скриншот публикации. Награду выдаёт администратор после проверки.\n\n"))
            c.execute("INSERT INTO schema_info (key, value) VALUES ('proof_task_seeded', ?)", (now_str(),))
        if c.execute("SELECT COUNT(*) n FROM schema_info WHERE key = 'friend_goals_seeded'").fetchone()["n"] == 0:
            c.executemany("INSERT INTO friend_goals (friends, reward) VALUES (?, ?)", DEFAULT_GOALS)
            c.execute("INSERT INTO schema_info (key, value) VALUES ('friend_goals_seeded', ?)", (now_str(),))


# ---------- события ----------

def event_effects(conn=None):
    """Итоговые эффекты действующих событий (максимум по каждому параметру)."""
    own = conn is None
    if own:
        from database.db import get_connection
        conn = get_connection()
    try:
        now = now_str()
        rows = conn.execute("""
            SELECT * FROM nexora_events WHERE active = 1
              AND (starts_at IS NULL OR TRIM(starts_at) = '' OR starts_at <= ?)
              AND (ends_at IS NULL OR TRIM(ends_at) = '' OR ends_at >= ?)""", (now, now)).fetchall()
    finally:
        if own:
            conn.close()
    fx = {"referral": 1.0, "photo": 1.0, "video": 1.0, "task": 1.0, "xp": 1.0,
          "discount": 0, "bonus": 0, "ids": []}
    for r in rows:
        r = dict(r)
        fx["ids"].append(r["id"])
        fx["referral"] = max(fx["referral"], float(r.get("referral_multiplier") or 1))
        fx["photo"] = max(fx["photo"], float(r.get("mult_photo") or 1))
        fx["video"] = max(fx["video"], float(r.get("mult_video") or 1))
        fx["task"] = max(fx["task"], float(r.get("mult_task") or 1))
        fx["xp"] = max(fx["xp"], float(r.get("mult_xp") or 1))
        fx["discount"] = max(fx["discount"], min(90, int(r.get("view_discount") or 0)))
        fx["bonus"] = max(fx["bonus"], int(r.get("bonus_nc") or 0))
    return fx


def claim_event_bonus(conn, user_id):
    """Разовый бонус события при первой активности. Возвращает выданные NC или 0."""
    now = now_str()
    got = 0
    for r in conn.execute("""
        SELECT id, bonus_nc FROM nexora_events WHERE active = 1 AND bonus_nc > 0
          AND (starts_at IS NULL OR TRIM(starts_at) = '' OR starts_at <= ?)
          AND (ends_at IS NULL OR TRIM(ends_at) = '' OR ends_at >= ?)""", (now, now)).fetchall():
        cur = conn.execute("INSERT OR IGNORE INTO event_bonus_claims (event_id, user_id, claimed_at) "
                           "VALUES (?, ?, ?)", (r["id"], int(user_id), now))
        if cur.rowcount == 1:
            ledger_apply(conn, user_id, int(r["bonus_nc"]), f"Бонус события #{r['id']}",
                         "event_bonus", ref=f"event:{r['id']}:{user_id}")
            got += int(r["bonus_nc"])
    return got


# ---------- XP и уровни ----------

def level_info(xp):
    """(уровень, xp в уровне, xp нужно до следующего). Уровень растёт плавно: 50·n² опыта."""
    xp = max(0, int(xp))
    level = int(math.sqrt(xp / 50)) + 1
    base = 50 * (level - 1) ** 2
    nxt = 50 * level ** 2
    return level, xp - base, nxt - base


def add_xp(conn, user_id, kind):
    """kind: view_photo | view_video | upload_photo | upload_video | task | ref_active | stars:<N>.
    Размеры наград задаются в панели; пользователю они не показываются."""
    if kind.startswith("stars:"):
        base = int(kind.split(":")[1]) * int(get_setting("xp_per_star"))
    else:
        base = int(get_setting("xp_" + kind))
    if base <= 0:
        return 0
    mult = event_effects(conn)["xp"]
    amount = scale(base, mult)
    conn.execute("UPDATE users SET xp = xp + ? WHERE user_id = ?", (amount, int(user_id)))
    return amount


# ---------- цели по друзьям ----------

def list_goals(active_only=False):
    with conn_ctx() as c:
        q = "SELECT * FROM friend_goals" + (" WHERE active = 1" if active_only else "") + " ORDER BY friends"
        return [dict(r) for r in c.execute(q)]


def add_goal(friends, reward):
    if int(friends) < 1 or int(reward) < 0:
        raise ValueError("Друзей ≥ 1, награда ≥ 0")
    with conn_ctx() as c:
        c.execute("INSERT INTO friend_goals (friends, reward) VALUES (?, ?)", (int(friends), int(reward)))


def update_goal(goal_id, **f):
    allowed = {k: v for k, v in f.items() if k in ("friends", "reward", "active")}
    if not allowed:
        return
    with conn_ctx() as c:
        c.execute(f"UPDATE friend_goals SET {', '.join(k + ' = ?' for k in allowed)} WHERE id = ?",
                  (*allowed.values(), int(goal_id)))


def delete_goal(goal_id):
    with conn_ctx() as c:
        c.execute("DELETE FROM friend_goals WHERE id = ?", (int(goal_id),))


def active_friends(conn, referrer_id):
    """Сколько приглашённых стали активными (достаточно просмотров)."""
    need = max(1, int(get_setting("friend_active_views")))
    return conn.execute("""
        SELECT COUNT(*) AS n FROM referrals r JOIN users u ON u.user_id = r.referred_id
        WHERE r.referrer_id = ? AND u.photos_viewed + u.videos_viewed >= ?""",
                        (int(referrer_id), need)).fetchone()["n"]


def check_friend_goals(conn, referrer_id):
    """Выдаёт цели по активным друзьям (один раз каждую). Возвращает уведомления."""
    n = active_friends(conn, referrer_id)
    notes = []
    for g in conn.execute("SELECT * FROM friend_goals WHERE active = 1 AND friends <= ? ORDER BY friends", (n,)):
        cur = conn.execute("INSERT OR IGNORE INTO friend_goal_awards (user_id, goal_id, amount, awarded_at) "
                           "VALUES (?, ?, ?, ?)", (int(referrer_id), g["id"], g["reward"], now_str()))
        if cur.rowcount == 1 and g["reward"] > 0:
            ledger_apply(conn, referrer_id, int(g["reward"]), f"Цель: {g['friends']} активных друзей",
                         "friend_goal", ref=f"goal:{g['id']}:{referrer_id}")
            notes.append((referrer_id, int(g["reward"]), f"цель — {g['friends']} активных друзей"))
    return notes


def goals_progress(user_id):
    """Для экрана рефералов: (активных друзей, [(цель, получена)], следующая цель или None)."""
    with conn_ctx() as c:
        n = active_friends(c, user_id)
        done = {r["goal_id"] for r in c.execute(
            "SELECT goal_id FROM friend_goal_awards WHERE user_id = ?", (int(user_id),))}
        goals = [dict(g) for g in c.execute("SELECT * FROM friend_goals WHERE active = 1 ORDER BY friends")]
    nxt = next((g for g in goals if g["id"] not in done and g["friends"] > n), None)
    return n, [(g, g["id"] in done) for g in goals], nxt


# ---------- скрытая функция: ежедневный бонус /bonus ----------

def claim_daily(user_id):
    """→ (ok, nc, streak). Бонус = daily_bonus + (серия-1), серия до 7 дней; пропуск дня сбрасывает серию."""
    from datetime import timedelta
    from database.db import tx, utcnow
    base = int(get_setting("daily_bonus") or 0)
    if base <= 0:
        return False, 0, 0
    today = utcnow().strftime("%Y-%m-%d")
    yest = (utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")
    with tx() as conn:
        row = conn.execute("SELECT * FROM daily_bonus WHERE user_id = ?", (int(user_id),)).fetchone()
        if row and row["last_day"] == today:
            return False, 0, row["streak"]
        streak = (row["streak"] + 1) if row and row["last_day"] == yest else 1
        streak = min(streak, 7)
        nc = base + streak - 1
        ledger_apply(conn, user_id, nc, "Ежедневный бонус", "daily", ref=f"daily:{user_id}:{today}")
        conn.execute("INSERT INTO daily_bonus VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET last_day = excluded.last_day, streak = excluded.streak", (int(user_id), today, streak))
        return True, nc, streak


# ---------- зеркала: бонус владельцу с оплат пользователей его бота ----------

def partner_pay_credit(conn, user_id, stars, charge, bot_id=None):
    """Оплата прошла через зеркало bot_id → владельцу зеркала доля в монетах (звёзды — только NEXORA).

    Учитывается именно зеркало, через которое сделана оплата (метка в ссылке Pay), а не то,
    через которое пользователь впервые пришёл. Владелец зеркала не получает звёзд.
    """
    pct = float(get_setting("partner_pay_pct") or 0)
    if pct <= 0 or stars <= 0 or not bot_id:
        return 0
    row = conn.execute("SELECT owner_id FROM partner_bots WHERE bot_id = ? AND status = 'active'",
                       (int(bot_id),)).fetchone()
    if not row or int(row["owner_id"]) == int(user_id):
        return 0
    from database.partners import tier
    nc = int(stars * pct / 100 * tier(bot_id)[1])     # доля владельца в монетах, с множителем уровня
    if nc > 0 and ledger_apply(conn, int(row["owner_id"]), nc, "Оплата в твоём зеркале",
                               "partner_pay", ref=f"pp:{charge}") is not None:
        return nc
    return 0


def partner_pay_reverse(conn, user_id, charge):
    """При возврате Stars забираем бонус владельца зеркала (не глубже нуля)."""
    prev = conn.execute("SELECT user_id, amount FROM economy_transactions WHERE kind = 'partner_pay' AND ref = ?",
                        (f"pp:{charge}",)).fetchone()
    if not prev:
        return
    owner = int(prev["user_id"])
    have = conn.execute("SELECT coins FROM users WHERE user_id = ?", (owner,)).fetchone()
    take = min(int(prev["amount"]), int(have["coins"] if have else 0))
    if take > 0:
        ledger_apply(conn, owner, -take, "Возврат оплаты в зеркале", "partner_pay_refund", ref=f"pp:{charge}")
