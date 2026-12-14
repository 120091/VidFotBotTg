"""Рефералы, награды за активность приглашённых и события (ивенты).

Правило множителей (понятное и без «двойного» умножения):
  * из активных событий берётся ОДИН — с наибольшим множителем (не суммируются);
  * VIP-множитель пригласившего применяется отдельно, один раз;
  итог = база × множитель события × VIP-множитель реферала.
"""
from datetime import timedelta

from config import ADMIN_IDS
from database.db import (
    DT_FMT,
    conn_ctx,
    get_setting,
    is_user_blocked,
    ledger_apply,
    now_str,
    parse_dt,
    scale,
    tx,
    utcnow,
    vip_multipliers,
)


# ==================================================
# СОБЫТИЯ
# ==================================================

def current_event(conn=None):
    """(множитель, event_id) действующего события или (1.0, None)."""
    own = conn is None
    if own:
        from database.db import get_connection
        conn = get_connection()
    try:
        now = now_str()
        rows = conn.execute("""
            SELECT id, referral_multiplier FROM nexora_events
            WHERE active = 1
              AND (starts_at IS NULL OR TRIM(starts_at) = '' OR starts_at <= ?)
              AND (ends_at IS NULL OR TRIM(ends_at) = '' OR ends_at >= ?)
        """, (now, now)).fetchall()
    finally:
        if own:
            conn.close()
    best, best_id = 1.0, None
    for r in rows:
        try:
            m = float(r["referral_multiplier"] or 1)
        except (TypeError, ValueError):
            continue
        if m > best:
            best, best_id = m, r["id"]
    return best, best_id


def get_current_referral_reward():
    mult, _ = current_event()
    return max(0, scale(int(get_setting("referral_bonus")), mult))


def create_event(title, multiplier=1.0, starts_at=None, ends_at=None, description=""):
    multiplier = float(multiplier)
    if multiplier < 1 or multiplier > 100:
        raise ValueError("Множитель должен быть от 1 до 100")
    if starts_at and ends_at and ends_at <= starts_at:
        raise ValueError("Окончание должно быть позже начала")
    with conn_ctx() as conn:
        cur = conn.execute("""
            INSERT INTO nexora_events
            (title, referral_multiplier, active, starts_at, ends_at, description)
            VALUES (?, ?, 1, ?, ?, ?)
        """, (str(title), multiplier, starts_at, ends_at, str(description or "")))
        return cur.lastrowid


def get_events(active_only=False):
    q = "SELECT * FROM nexora_events"
    if active_only:
        q += " WHERE active = 1"
    q += " ORDER BY id DESC"
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(q)]


def get_event(event_id):
    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT * FROM nexora_events WHERE id = ?", (int(event_id),)
        ).fetchone()
        return dict(row) if row else None


def update_event(event_id, **fields):
    allowed = {"title", "referral_multiplier", "starts_at", "ends_at", "description"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            vals.append(v)
    if not sets:
        return False
    vals.append(int(event_id))
    with conn_ctx() as conn:
        return conn.execute(
            f"UPDATE nexora_events SET {', '.join(sets)} WHERE id = ?", vals
        ).rowcount > 0


def set_event_active(event_id, active):
    with conn_ctx() as conn:
        return conn.execute(
            "UPDATE nexora_events SET active = ? WHERE id = ?",
            (int(bool(active)), int(event_id)),
        ).rowcount > 0


def delete_event(event_id):
    with conn_ctx() as conn:
        return conn.execute(
            "DELETE FROM nexora_events WHERE id = ?", (int(event_id),)
        ).rowcount > 0


def event_stats(event_id):
    with conn_ctx() as conn:
        regs = conn.execute("""
            SELECT COUNT(*) AS n, COALESCE(SUM(reg_reward), 0) AS nc
            FROM referrals WHERE event_id = ?""", (int(event_id),)).fetchone()
        act = conn.execute("""
            SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS nc
            FROM referral_awards WHERE event_id = ? AND amount > 0
        """, (int(event_id),)).fetchone()
    return {
        "referrals": regs["n"], "reg_nc": regs["nc"],
        "activity_awards": act["n"], "activity_nc": act["nc"],
    }


# ==================================================
# РЕГИСТРАЦИЯ РЕФЕРАЛА
# ==================================================

def register_referral(referrer_id, referred_id):
    """Регистрирует приглашение и начисляет награду пригласившему.

    Возвращает dict(reward, event_id) или None, если приглашение отклонено
    (самореферал, повтор, блокировка, превышен лимит и т.д.).
    """
    referrer_id, referred_id = int(referrer_id), int(referred_id)

    if (
        referrer_id == referred_id
        or referred_id in ADMIN_IDS
        or is_user_blocked(referrer_id)
        or is_user_blocked(referred_id)
    ):
        return None

    limit = int(get_setting("ref_daily_limit"))

    with tx() as conn:
        if not conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (referrer_id,)
        ).fetchone():
            return None
        if not conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (referred_id,)
        ).fetchone():
            return None

        # пригласить можно только одного и того же человека один раз,
        # а взаимные приглашения (A→B и B→A) не поощряются
        if conn.execute(
            "SELECT 1 FROM referrals WHERE referred_id = ? OR "
            "(referrer_id = ? AND referred_id = ?)",
            (referred_id, referred_id, referrer_id),
        ).fetchone():
            return None

        if limit > 0:
            since = (utcnow() - timedelta(hours=24)).strftime(DT_FMT)
            recent = conn.execute(
                "SELECT COUNT(*) AS n FROM referrals "
                "WHERE referrer_id = ? AND created_at >= ?",
                (referrer_id, since),
            ).fetchone()["n"]
            if recent >= limit:
                return None

        mult, event_id = current_event(conn)
        base = max(0, int(get_setting("referral_bonus")))
        ref_mult = vip_multipliers(referrer_id)[1]
        reward = scale(base, mult * ref_mult)

        conn.execute("""
            INSERT INTO referrals (referred_id, referrer_id, created_at,
                                   reg_reward, event_id)
            VALUES (?, ?, ?, ?, ?)
        """, (referred_id, referrer_id, now_str(), reward, event_id))

        if reward > 0:
            ledger_apply(
                conn, referrer_id, reward,
                f"Реферальная награда (приглашён {referred_id})",
                "referral", ref=f"ref:{referred_id}",
            )
        bonus = max(0, int(get_setting("referred_bonus") or 0))
        if bonus > 0:
            ledger_apply(conn, referred_id, bonus, "Бонус за вход по приглашению",
                         "referred_bonus", ref=f"refd:{referred_id}")
        return {"reward": reward, "event_id": event_id}


# ==================================================
# НАГРАДЫ ЗА АКТИВНОСТЬ ПРИГЛАШЁННЫХ
# ==================================================

def referral_activity_conn(conn, referred_id):
    """Вызывается внутри транзакции после успешного просмотра.

    Возвращает список (referrer_id, amount, description) для уведомлений.
    Повторных начислений не бывает: UNIQUE (referred_id, kind, key).
    """
    ref = conn.execute(
        "SELECT * FROM referrals WHERE referred_id = ?", (int(referred_id),)
    ).fetchone()
    if not ref:
        return []

    user = conn.execute(
        "SELECT photos_viewed, videos_viewed FROM users WHERE user_id = ?",
        (int(referred_id),),
    ).fetchone()
    photos, videos = int(user["photos_viewed"]), int(user["videos_viewed"])
    referrer_id = ref["referrer_id"]

    event_mult, event_id = current_event(conn)
    act_mult = vip_multipliers(referrer_id)[2]
    total_mult = event_mult * act_mult

    notes = []

    def award(kind, key, base, text):
        base = int(base)
        if base <= 0:
            return
        cur = conn.execute("""
            INSERT OR IGNORE INTO referral_awards
            (referred_id, referrer_id, kind, key, amount, event_id)
            VALUES (?, ?, ?, ?, 0, ?)
        """, (referred_id, referrer_id, kind, key, event_id))
        if cur.rowcount != 1:
            return
        amount = scale(base, total_mult)
        conn.execute(
            "UPDATE referral_awards SET amount = ? WHERE referred_id = ? AND kind = ? AND key = ?",
            (amount, referred_id, kind, key),
        )
        if amount > 0:
            ledger_apply(
                conn, referrer_id, amount, f"Активность приглашённого {referred_id}: {text}",
                "referral_activity", ref=f"ra:{referred_id}:{kind}:{key}",
            )
            conn.execute(
                "UPDATE referrals SET activity_reward = activity_reward + ? WHERE referred_id = ?",
                (amount, referred_id),
            )
            notes.append((referrer_id, amount, text))

    # --- разовые пороги ---
    for m in conn.execute(
        "SELECT * FROM referral_milestones WHERE active = 1 ORDER BY id"
    ).fetchall():
        if photos >= m["photos"] and videos >= m["videos"]:
            award("milestone", f"m{m['id']}", m["reward"],
                  f"{m['photos']} фото + {m['videos']} видео")

    # --- повторяющиеся награды «каждые N» ---
    for col, count, n_key, r_key, label in (
        ("photo_blocks", photos, "ref_per_photos_n", "ref_per_photos_reward", "фото"),
        ("video_blocks", videos, "ref_per_videos_n", "ref_per_videos_reward", "видео"),
    ):
        n = int(get_setting(n_key))
        per = int(get_setting(r_key))
        if n <= 0 or per <= 0:
            continue
        blocks = count // n
        done = int(ref[col])
        if blocks > done:
            kind = "photos_block" if label == "фото" else "videos_block"
            award(kind, f"{done + 1}-{blocks}", (blocks - done) * per,
                  f"+{(blocks - done) * n} {label}")
            conn.execute(
                f"UPDATE referrals SET {col} = ? WHERE referred_id = ?",
                (blocks, referred_id),
            )
    from database.economy_ext import check_friend_goals
    notes += check_friend_goals(conn, referrer_id)
    return notes


# ==================================================
# СТАТИСТИКА
# ==================================================

def get_referral_stats(user_id):
    """Количество приглашённых (для совместимости)."""
    with conn_ctx() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS n FROM referrals WHERE referrer_id = ?",
            (int(user_id),),
        ).fetchone()["n"])


def referral_overview(user_id):
    with conn_ctx() as conn:
        r = conn.execute("""
            SELECT COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN u.photos_viewed + u.videos_viewed > 0 THEN 1 ELSE 0 END), 0) AS active,
                   COALESCE(SUM(u.photos_viewed), 0) AS photos,
                   COALESCE(SUM(u.videos_viewed), 0) AS videos,
                   COALESCE(SUM(r.reg_reward), 0) AS reg_nc,
                   COALESCE(SUM(r.activity_reward), 0) AS act_nc
            FROM referrals r LEFT JOIN users u ON u.user_id = r.referred_id
            WHERE r.referrer_id = ?
        """, (int(user_id),)).fetchone()
        milestones = [dict(m) for m in conn.execute(
            "SELECT * FROM referral_milestones WHERE active = 1 ORDER BY id")]
        for m in milestones:
            m["reached"] = conn.execute("""
                SELECT COUNT(*) AS n FROM referral_awards
                WHERE referrer_id = ? AND kind = 'milestone' AND key = ?
            """, (int(user_id), f"m{m['id']}")).fetchone()["n"]
    out = dict(r)
    out["milestones"] = milestones
    return out


def list_referred(user_id, limit=10, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT u.first_name, u.username, u.photos_viewed, u.videos_viewed,
                   r.reg_reward, r.activity_reward, r.created_at
            FROM referrals r LEFT JOIN users u ON u.user_id = r.referred_id
            WHERE r.referrer_id = ?
            ORDER BY r.created_at DESC LIMIT ? OFFSET ?
        """, (int(user_id), int(limit), int(offset)))]


# ==================================================
# ПОРОГИ (редактируются в GOD PANEL)
# ==================================================

def get_milestones(active_only=False):
    q = "SELECT * FROM referral_milestones"
    if active_only:
        q += " WHERE active = 1"
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(q + " ORDER BY id")]


def add_milestone(photos, videos, reward):
    photos, videos, reward = int(photos), int(videos), int(reward)
    if photos < 0 or videos < 0 or reward <= 0 or photos + videos == 0:
        raise ValueError("Некорректный порог")
    with conn_ctx() as conn:
        return conn.execute(
            "INSERT INTO referral_milestones (photos, videos, reward) VALUES (?, ?, ?)",
            (photos, videos, reward),
        ).lastrowid


def update_milestone(mid, **fields):
    sets, vals = [], []
    for k in ("photos", "videos", "reward", "active"):
        if fields.get(k) is not None:
            if int(fields[k]) < 0:
                raise ValueError("Значение не может быть отрицательным")
            sets.append(f"{k} = ?")
            vals.append(int(fields[k]))
    if not sets:
        return False
    vals.append(int(mid))
    with conn_ctx() as conn:
        return conn.execute(
            f"UPDATE referral_milestones SET {', '.join(sets)} WHERE id = ?", vals
        ).rowcount > 0


def delete_milestone(mid):
    # деактивируем, а не удаляем: выданные награды ссылаются на id порога
    return update_milestone(mid, active=0)
