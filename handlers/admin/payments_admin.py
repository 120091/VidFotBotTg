import csv
import io

from aiogram import F
from aiogram.types import BufferedInputFile, CallbackQuery

from database import paydb
from database.social import analytics
from handlers.admin.base import PAGE, audit, back_row, new_router, pager
from handlers.common import esc, kb, safe_edit

router = new_router()
STATUSES = {"all": "Все", "fulfilled": "✅ Выданы", "received": "⏳ Не выданы", "refunded": "↩️ Возвраты", "failed": "⚠️ Ошибки"}
KINDS = {"nc": "NC", "vip": "VIP", "support": "донат", "legacy": "ранний платёж"}


@router.callback_query(F.data == "god_pay")
async def home(callback: CallbackQuery):
    await callback.answer()
    s = paydb.pay_stats()
    await safe_edit(
        callback.message,
        "💳 <b>Платежи (Telegram Stars)</b>\n\n"
        f"⭐ Получено Stars: <b>{s['stars']}</b>\n"
        f"✅ Успешных: {s['ok']} · ⚠️ с ошибкой: {s['failed']} · ↩️ возвратов: {s['refunded']}\n"
        f"💰 Покупок NC: {s['nc_purchases']} · 💎 VIP: {s['vip_purchases']}\n"
        f"❤️ Донатов: {s['donations']} ({s['donated_stars']}⭐)\n\n"
        "Возврат средств: в боте Nexora Pay команда <code>/refund ID_платежа</code> "
        "(откатывает и NC/VIP).",
        kb([[(v, f"god_pl_{k}_0")] for k, v in STATUSES.items()] + [back_row()]))


@router.callback_query(F.data.regexp(r"^god_pl_\w+_\d+$"))
async def lst(callback: CallbackQuery):
    _, _, st, page = callback.data.split("_")
    page = int(page)
    rows = paydb.list_payments(status=None if st == "all" else st, limit=PAGE + 1, offset=page * PAGE)
    await callback.answer()
    lines = [f"<b>#{r['id']}</b> {str(r['created_at'])[5:16]} · <code>{r['user_id']}</code> · "
             f"{r['amount']}⭐ · {KINDS.get(r['kind'], r['kind'])}"
             f"{(' +' + str(r['nc']) + ' NC') if r['nc'] else ''}"
             f"{(' +' + str(r['vip_days']) + 'д') if r['vip_days'] else ''} · {r['status']}"
             for r in rows[:PAGE]]
    nav = pager(f"god_pl_{st}_", page, len(rows) > PAGE)
    await safe_edit(callback.message, f"💳 <b>{STATUSES[st]}</b>\n\n" + ("\n".join(lines) or "Пусто."),
                    kb(([nav] if nav else []) + [back_row("god_pay")]))
