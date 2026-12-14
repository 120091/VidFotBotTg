"""Отправка автоматических рассылок (по расписанию, вручную или тест себе)."""
import asyncio

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database import autopost
from database.db import now_str
from services import botpool

RUNNING = set()


def markup(p):
    if p["button_text"] and p["button_url"]:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=p["button_text"], url=p["button_url"])]])
    return None


async def _send(uid, p):
    try:
        return await botpool.notify_user(uid, p["text"], reply_markup=markup(p), disable_web_page_preview=True)
    except TelegramBadRequest:
        return False


async def send_test(p, admin_id):
    return await _send(admin_id, p)


async def run(pid):
    """Отправляет пост аудитории. Повторный запуск того же поста параллельно блокируется."""
    p = autopost.get(pid)
    if not p or pid in RUNNING:
        return 0
    RUNNING.add(pid)
    autopost.update(pid, last_run=now_str())          # сначала отметка — защита от двойной отправки
    sent = 0
    try:
        rate = 20.0
        for uid in autopost.audience(p["segment"]):
            if await _send(uid, p):
                sent += 1
            await asyncio.sleep(1 / rate)
        autopost.update(pid, sent_total=p["sent_total"] + sent)
    finally:
        RUNNING.discard(pid)
    return sent


async def tick():
    """Вызывается планировщиком: запускает все наступившие включённые рассылки."""
    for p in autopost.list_all():
        if p["active"] and autopost.is_due(p) and p["id"] not in RUNNING:
            asyncio.create_task(run(p["id"]))


async def daily_summary():
    """Раз в сутки (в заданный час UTC) — короткая сводка владельцам. Только реальные цифры из базы."""
    from datetime import timedelta
    from config import OWNER_IDS
    from database.content import count_content, count_reported
    from database.db import conn_ctx, get_setting, set_setting, utcnow, DT_FMT
    if not int(get_setting("daily_summary") or 0):
        return
    now = utcnow()
    today = now.strftime("%Y-%m-%d")
    if now.hour < int(get_setting("daily_summary_hour") if get_setting("daily_summary_hour") not in (None, "") else 9) or get_setting("daily_summary_last") == today:
        return
    set_setting("daily_summary_last", today)          # сначала отметка — не слать дважды
    cut = (now - timedelta(days=1)).strftime(DT_FMT)
    with conn_ctx() as c:
        new = c.execute("SELECT COUNT(*) FROM users WHERE registered_at >= ?", (cut,)).fetchone()[0]
        active = c.execute("SELECT COUNT(*) FROM users WHERE last_seen >= ?", (cut,)).fetchone()[0]
        views = c.execute("SELECT COUNT(*) FROM views_log WHERE created_at >= ? AND delivered = 1", (cut,)).fetchone()[0]
        uploads = c.execute("SELECT COUNT(*) FROM content WHERE created_at >= ?", (cut,)).fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        streaking = c.execute("SELECT COUNT(*) FROM user_streak WHERE last_day = ? AND streak >= 3",
                              (today,)).fetchone()[0]
    try:
        from database import games as _g
        _st = _g.stats(1)
        gb = sum((v["bet"] or 0) for v in _st.values())
        gp = sum((v["pay"] or 0) for v in _st.values())
    except Exception:
        gb = gp = 0
    text = ("📊 <b>Сводка NEXORA за сутки</b>\n\n"
            f"🆕 Новых пользователей: <b>{new}</b> (всего {total})\n"
            f"🔥 Были активны: <b>{active}</b> · в серии 3+ дней: <b>{streaking}</b>\n"
            f"👀 Просмотров: <b>{views}</b>\n"
            f"📤 Загружено материалов: <b>{uploads}</b>\n"
            f"🎮 Игры: ставки <b>{gb}</b> · выплаты <b>{gp}</b> · прибыль бота <b>{gb - gp:+d}</b> NC\n"
            f"⏳ На модерации: <b>{count_content('pending')}</b> · 🚩 жалоб: <b>{count_reported()}</b>")
    for owner in sorted(OWNER_IDS):
        await botpool.notify_user(owner, text)
