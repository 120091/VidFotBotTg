"""Серия дней (как в TikTok): каждый день, когда человек что-то делает в боте, продлевает серию.
Серия «включается» с N-го дня подряд (по умолчанию 3) — с этого дня и дальше каждый день платит монеты.
Пропуск дня обнуляет серию. Дни считаются по UTC."""
from datetime import timedelta

from database.db import conn_ctx, get_setting, ledger_apply, tx, utcnow

MILESTONES = (7, 14, 30, 60, 100)
_SEEN = {}          # uid -> день, чтобы не трогать базу на каждом сообщении


def ensure_schema():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS user_streak (
            user_id INTEGER PRIMARY KEY, last_day TEXT, streak INTEGER NOT NULL DEFAULT 0,
            best INTEGER NOT NULL DEFAULT 0, days_total INTEGER NOT NULL DEFAULT 0)""")


def reward_for(streak):
    """Сколько NC за день серии (0, если серия ещё не началась или система выключена)."""
    start = max(1, int(get_setting("streak_start_days") or 3))
    if not int(get_setting("streak_enabled") or 0) or streak < start:
        return 0
    base = int(get_setting("streak_base") or 0)
    step = int(get_setting("streak_step") or 0)
    cap = int(get_setting("streak_cap") or 0) or 10 ** 6
    return min(base + step * (streak - start), cap)


def milestone_bonus(streak):
    if streak not in MILESTONES or not int(get_setting("streak_enabled") or 0):
        return 0
    return int(get_setting(f"streak_m{streak}") or 0)


def touch(user_id):
    """Отмечает активность. → None (сегодня уже отмечен) или {'streak','nc','milestone','start'}."""
    today = utcnow().strftime("%Y-%m-%d")
    if _SEEN.get(user_id) == today:
        return None
    yest = (utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")
    with tx() as conn:
        row = conn.execute("SELECT * FROM user_streak WHERE user_id = ?", (int(user_id),)).fetchone()
        if row and row["last_day"] == today:
            _SEEN[user_id] = today
            return None
        streak = (row["streak"] + 1) if row and row["last_day"] == yest else 1
        best = max(streak, row["best"] if row else 0)
        total = (row["days_total"] if row else 0) + 1
        conn.execute("INSERT INTO user_streak VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET last_day = excluded.last_day, streak = excluded.streak, best = excluded.best, days_total = excluded.days_total",
                     (int(user_id), today, streak, best, total))
        nc = reward_for(streak)
        ms = milestone_bonus(streak)
        if nc:
            ledger_apply(conn, user_id, nc, f"Серия: {streak} дн.", "streak", ref=f"streak:{user_id}:{today}")
        if ms:
            ledger_apply(conn, user_id, ms, f"Серия {streak} дней — бонус", "streak_ms",
                         ref=f"streakms:{user_id}:{streak}:{today}")
    _SEEN[user_id] = today
    return {"streak": streak, "nc": nc, "milestone": ms,
            "start": max(1, int(get_setting("streak_start_days") or 3))}


def adjust(user_id, delta):
    """Ручная правка серии админом (только выбранному пользователю).

    Плюс продлевает серию и держит её «живой» (её не обнулит пропуск дня),
    минус укорачивает; ниже нуля не опускаем. → новое значение серии.
    """
    delta = int(delta)
    today = utcnow().strftime("%Y-%m-%d")
    with tx() as conn:
        row = conn.execute("SELECT * FROM user_streak WHERE user_id = ?", (int(user_id),)).fetchone()
        cur = int(row["streak"] or 0) if row else 0
        best = int(row["best"] or 0) if row else 0
        total = int(row["days_total"] or 0) if row else 0
        new = max(0, cur + delta)
        best = max(best, new)
        last_day = today if delta > 0 else (row["last_day"] if row else None)
        if row:
            conn.execute("UPDATE user_streak SET streak = ?, best = ?, last_day = ? WHERE user_id = ?",
                         (new, best, last_day, int(user_id)))
        else:
            conn.execute("INSERT INTO user_streak VALUES (?,?,?,?,?)",
                         (int(user_id), last_day, new, best, total))
    _SEEN.pop(int(user_id), None)
    return new


def info(user_id):
    """Текущая серия для показа: если вчера не заходил (и сегодня ещё нет) — серия под угрозой, но жива."""
    today = utcnow().strftime("%Y-%m-%d")
    yest = (utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM user_streak WHERE user_id = ?", (int(user_id),)).fetchone()
    if not r:
        return {"streak": 0, "best": 0, "alive": False, "today": False, "days_total": 0}
    alive = r["last_day"] in (today, yest)
    return {"streak": r["streak"] if alive else 0, "best": r["best"], "alive": alive,
            "today": r["last_day"] == today, "days_total": r["days_total"]}


def message(lang, ev):
    """Короткое сообщение пользователю об итоге дня."""
    s, start = ev["streak"], ev["start"]
    if lang == "en":
        if ev["nc"] or ev["milestone"]:
            t = f"🔥 <b>Streak: {s} days</b> · +{ev['nc']} NC"
            return t + (f"\n🏅 Milestone bonus: <b>+{ev['milestone']} NC</b>" if ev["milestone"] else "")
        if s == 1:
            return None
        return f"🔥 Streak: <b>{s}</b> day(s). Coins start from day {start} — keep coming back!"
    if ev["nc"] or ev["milestone"]:
        t = f"🔥 <b>Серия: {s} дн.</b> · +{ev['nc']} NC"
        return t + (f"\n🏅 Бонус за рубеж: <b>+{ev['milestone']} NC</b>" if ev["milestone"] else "") \
            + "\nЗаходи завтра — серия растёт, награда тоже."
    if s == 1:
        return None
    return f"🔥 Серия: <b>{s}</b> дн. Монеты начнутся с {start}-го дня подряд — не пропускай!"


def badges(uid, lang="ru"):
    """Значки считаются на лету из реальных данных — ничего не хранится и не подделывается."""
    from database.db import get_user, vip_info
    u = get_user(uid) or {}
    out = []
    views = u.get("photos_viewed", 0) + u.get("videos_viewed", 0)
    with conn_ctx() as c:
        friends = c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (int(uid),)).fetchone()[0]
        authored = c.execute("SELECT COUNT(*) FROM content WHERE owner_id = ? AND status = 'approved'",
                             (int(uid),)).fetchone()[0]
        st = c.execute("SELECT best FROM user_streak WHERE user_id = ?", (int(uid),)).fetchone()
    best = st["best"] if st else 0
    ru = lang != "en"
    if friends >= 1: out.append("🤝 " + ("Первый друг" if ru else "First friend"))
    if friends >= 10: out.append("🌟 " + ("10 друзей" if ru else "10 friends"))
    if views >= 100: out.append("👀 " + ("100 просмотров" if ru else "100 views"))
    if authored >= 1: out.append("📤 " + ("Автор" if ru else "Author"))
    if best >= 7: out.append("🔥 " + ("Серия 7" if ru else "7-day streak"))
    if best >= 30: out.append("🏆 " + ("Серия 30" if ru else "30-day streak"))
    try:
        if vip_info(uid)["active"]: out.append("💎 VIP")
    except Exception:
        pass
    return out
