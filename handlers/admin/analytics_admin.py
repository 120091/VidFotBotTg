import csv
import io

from aiogram import F
from aiogram.types import BufferedInputFile, CallbackQuery

from database.social import analytics
from handlers.admin.base import audit, back_row, new_router
from handlers.common import kb, safe_edit

router = new_router()
PERIODS = {1: "Сутки", 7: "7 дней", 30: "30 дней", 0: "Всё время"}


def render(days):
    d = analytics(days or None)
    p = d["pay"]
    return (f"📊 <b>Аналитика · {PERIODS[days]}</b>\n\n"
            f"<b>Пользователи</b>\n👥 Всего: {d['users']}\n🆕 За сутки: {d['new_day']} · за неделю: {d['new_week']}"
            f" · за период: {d['new_period']}\n🔥 Активных за сутки: {d['active_day']} · за неделю: {d['active_week']}\n"
            f"🚫 Заблокировано: {d['blocked']} · остановили бота: {d['bot_stopped']}\n\n"
            f"<b>Контент</b>\n📸 Фото: {d['photos']} · 🎬 Видео: {d['videos']}\n"
            f"✅ Одобрено: {d['approved']} · ⏳ Ждёт: {d['pending']} · ❌ Отклонено: {d['rejected']} · 🙈 Скрыто: {d['hidden']}\n"
            f"👀 Просмотров: всего {d['views_total']}, за период {d['views_period']}\n\n"
            f"<b>Активность</b>\n👥 Рефералов: {d['referrals']}\n📋 Заданий выполнено: {d['tasks_done']}\n"
            f"💎 VIP сейчас: {d['vip_active']}\n🆘 Открытых обращений: {d['tickets_open']}\n"
            f"📸 Отчётов на проверке: {d['submissions_pending']}\n\n"
            f"<b>Деньги</b>\n🪙 NC в экономике: {d['coins_total']}\n⭐ Получено Stars: {p['stars']}\n"
            f"✅ Успешных платежей: {p['ok']} · ⚠️ неуспешных: {p['failed']} · ↩️ возвратов: {p['refunded']}\n"
            f"🛒 Покупок NC: {p['nc_purchases']} · VIP: {p['vip_purchases']} · ❤️ донатов: {p['donations']} ({p['donated_stars']}⭐)"), d


@router.callback_query(F.data.regexp(r"^god_an_\d+$"))
async def show(callback: CallbackQuery):
    days = int(callback.data.rsplit("_", 1)[1])
    if days not in PERIODS:
        await callback.answer()
        return
    text, _ = render(days)
    await callback.answer()
    await safe_edit(callback.message, text, kb([
        [(("• " if k == days else "") + v, f"god_an_{k}") for k, v in PERIODS.items()],
        [("📥 Экспорт CSV", f"god_anx_{days}")], back_row()]))


@router.callback_query(F.data.regexp(r"^god_anx_\d+$"))
async def export(callback: CallbackQuery):
    days = int(callback.data.rsplit("_", 1)[1])
    _, d = render(days)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["metric", "value"])
    for k, v in d.items():
        if k == "pay":
            for kk, vv in v.items():
                w.writerow([f"pay_{kk}", vv])
        else:
            w.writerow([k, v])
    audit(callback, "analytics_export", details=PERIODS[days])
    await callback.answer()
    await callback.message.answer_document(
        BufferedInputFile(buf.getvalue().encode("utf-8-sig"), f"nexora_analytics_{days or 'all'}.csv"))
