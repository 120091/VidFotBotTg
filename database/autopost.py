"""Автоматические рассылки: пост + расписание + аудитория. Работают сами, пока включены."""
from datetime import timedelta

from database.db import DT_FMT, conn_ctx, now_str, parse_dt, tx, utcnow

SEGMENTS = {
    "all": "👥 Все",
    "active7": "🔥 Активные (7 дней)",
    "inactive7": "💤 Неактивные 7+ дней",
    "vip": "💎 VIP",
    "novip": "🙂 Без VIP",
    "new3": "🆕 Новички (3 дня)",
    "streak_risk": "🔥 Серия под угрозой (заходили вчера, сегодня ещё нет)",
}

TEMPLATES = {
    "promo": ("🎁 Промокоды в канале",
              "🎁 <b>Промокоды раздаём в нашем канале!</b>\nЗабери NC и VIP, пока коды не закончились 👇",
              "📢 Открыть канал", "all", 24, 12, True),
    "bonus": ("🔥 Ежедневный бонус",
              "🔥 <b>Не забывай про бонус дня!</b>\nНапиши /bonus — чем длиннее серия, тем больше награда.",
              "", "active7", 0, 9, False),
    "content": ("🎬 Новый контент",
                "🎬 <b>В боте новые материалы!</b>\nЗагляни: «Смотреть» → видео или фото.",
                "", "all", 0, 18, False),
    "invite": ("👥 Приведи друзей",
               "👥 <b>Приглашай друзей</b> и получай NC!\nЗа 1, 3, 5 и 10 друзей — отдельные бонусы. Раздел «Рефералы».",
               "", "active7", 0, 15, False),
    "comeback": ("💤 Мы скучали",
                 "💤 <b>Давно не заходил?</b>\nТебя ждёт бонус — загляни в бота и напиши /bonus.",
                 "", "inactive7", 0, 17, False),
    "streak_risk": ("🔥 Серия под угрозой",
                    "🔥 <b>Твоя серия может сгореть!</b>\nЗайди в бота сегодня — нажми /start или «Смотреть» — и серия продолжится.",
                    "", "streak_risk", 0, 19, False),
    "sale": ("🏷 Скидки сегодня",
             "🏷 <b>Сегодня скидки и акции!</b>\nЗагляни в «Магазин» — успей, пока действует.",
             "", "all", 0, -1, False),
    "update": ("🔄 Бот обновлён",
               "🔄 <b>Бот обновлён!</b>\nНовые функции уже внутри, меню обновится само при первом действии — /start нажимать не нужно.",
               "", "all", 0, -1, False),
    "games": ("🎮 Игры на монеты",
              "🎮 <b>10 игр на NC!</b>\nКубик, слоты, мины, дуэли и другие — раздел «Игры». Играй с умом 😉",
              "", "active7", 0, 20, False),
    "mirror": ("🤖 Свой бот",
               "🤖 <b>Создай своего бота-зеркало!</b>\nРаздел «Мои боты»: вставь токен или создай бота в пару кликов — и получай бонусы за его аудиторию.",
               "", "all", 0, 16, False),
    "weekend": ("🎉 Выходные",
                "🎉 <b>Выходные в NEXORA!</b>\nЗаходи за бонусом дня, играй и приглашай друзей — награды ждут.",
                "", "all", 0, 11, False),
    "tasks": ("✅ Задания",
              "✅ <b>Новые задания!</b>\nВыполни и забери NC — раздел «Задания».",
              "", "active7", 0, 13, False),
    "vip": ("💎 Про VIP",
            "💎 <b>VIP</b>: бесплатные просмотры и повышенные награды. Открой «Магазин».",
            "", "novip", 0, 19, False),
}


def ensure_schema():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS auto_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, text TEXT NOT NULL,
            button_text TEXT DEFAULT '', button_url TEXT DEFAULT '', segment TEXT NOT NULL DEFAULT 'all',
            every_hours INTEGER NOT NULL DEFAULT 0, at_hour INTEGER NOT NULL DEFAULT -1,
            active INTEGER NOT NULL DEFAULT 0, last_run TEXT, sent_total INTEGER NOT NULL DEFAULT 0,
            created_at TEXT)""")


def create(title, text, button_text="", button_url="", segment="all", every_hours=0, at_hour=-1, active=0):
    if segment not in SEGMENTS:
        raise ValueError("неизвестная аудитория")
    with conn_ctx() as c:
        return c.execute("""INSERT INTO auto_posts (title, text, button_text, button_url, segment,
                            every_hours, at_hour, active, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                         (title[:60], text, button_text, button_url, segment, int(every_hours),
                          int(at_hour), int(active), now_str())).lastrowid


def get(pid):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM auto_posts WHERE id = ?", (int(pid),)).fetchone()
        return dict(r) if r else None


def list_all():
    with conn_ctx() as c:
        return [dict(r) for r in c.execute("SELECT * FROM auto_posts ORDER BY id")]


def update(pid, **f):
    allowed = {"title", "text", "button_text", "button_url", "segment", "every_hours", "at_hour",
               "active", "last_run", "sent_total"}
    f = {k: v for k, v in f.items() if k in allowed}
    if not f:
        return
    with conn_ctx() as c:
        c.execute(f"UPDATE auto_posts SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), int(pid)))


def delete(pid):
    with conn_ctx() as c:
        c.execute("DELETE FROM auto_posts WHERE id = ?", (int(pid),))


def schedule_text(p):
    if p["at_hour"] >= 0:
        return f"каждый день в {p['at_hour']:02d}:00 UTC"
    if p["every_hours"] > 0:
        return f"каждые {p['every_hours']} ч"
    return "не задано (только вручную)"


def is_due(p, now=None):
    """Пора ли отправлять. Ежедневный — раз в сутки в нужный час; интервальный — через N часов после прошлого."""
    now = now or utcnow()
    last = parse_dt(p["last_run"])
    if p["at_hour"] >= 0:
        slot = now.replace(minute=0, second=0, microsecond=0)
        return now.hour >= p["at_hour"] and (not last or last.date() < now.date())
    if p["every_hours"] > 0:
        return not last or now - last >= timedelta(hours=p["every_hours"])
    return False


def audience(segment):
    now = utcnow()
    cut7 = (now - timedelta(days=7)).strftime(DT_FMT)
    cut3 = (now - timedelta(days=3)).strftime(DT_FMT)
    nowS = now.strftime(DT_FMT)
    vip = "(COALESCE(vip_until,'') > ? OR COALESCE(vip_award_until,'') > ?)"
    cond, params = {
        "all": ("1=1", ()),
        "active7": ("last_seen >= ?", (cut7,)),
        "inactive7": ("COALESCE(last_seen,'') < ?", (cut7,)),
        "vip": (vip, (nowS, nowS)),
        "novip": (f"NOT {vip}", (nowS, nowS)),
        "new3": ("registered_at >= ?", (cut3,)),
        "streak_risk": ("user_id IN (SELECT user_id FROM user_streak WHERE last_day = ? AND streak >= 2)",
                        ((now - timedelta(days=1)).strftime("%Y-%m-%d"),)),
    }[segment]
    with conn_ctx() as c:
        return [r["user_id"] for r in c.execute(
            f"""SELECT user_id FROM users WHERE bot_blocked = 0
                AND user_id NOT IN (SELECT user_id FROM blocked_users)
                AND user_id NOT IN (SELECT user_id FROM user_prefs WHERE notify = 0) AND {cond} ORDER BY user_id""", params)]
