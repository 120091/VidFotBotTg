from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import get_user
from database.social import (
    TICKET_CATEGORIES,
    TICKET_STATUSES,
    add_ticket_message,
    get_ticket,
    list_tickets,
    set_ticket_status,
    ticket_counts,
    ticket_messages,
)
from handlers.admin.base import PAGE, S, audit, back_row, new_router, pager
from handlers.common import esc, kb, safe_edit
from services import botpool
from services.i18n import t

router = new_router()
FILTERS = {"open": "🆕 Открытые", "solved": "✅ Решённые", "closed": "🔒 Закрытые", "all": "📚 Все"}


@router.callback_query(F.data == "god_tickets")
async def home(callback: CallbackQuery):
    await callback.answer()
    c = ticket_counts()
    await safe_edit(callback.message, "🆘 <b>Поддержка</b>\n\n" + "\n".join(
        f"{TICKET_STATUSES[k]}: {c.get(k, 0)}" for k in TICKET_STATUSES),
        kb([[(v, f"god_tl_{k}_0")] for k, v in FILTERS.items()] + [back_row()]))


@router.callback_query(F.data.regexp(r"^god_tl_\w+_\d+$"))
async def lst(callback: CallbackQuery):
    _, _, flt, page = callback.data.split("_")
    page = int(page)
    rows = list_tickets(None if flt == "all" else flt, limit=PAGE + 1, offset=page * PAGE)
    await callback.answer()
    btns = [[(f"#{r['id']} {TICKET_STATUSES[r['status']][:2]} {r['first_name'] or r['user_id']}: {r['subject'][:22]}",
              f"god_tk_{r['id']}")] for r in rows[:PAGE]]
    nav = pager(f"god_tl_{flt}_", page, len(rows) > PAGE)
    await safe_edit(callback.message, f"🆘 <b>{FILTERS[flt]}</b>" + ("" if btns else "\n\nПусто."),
                    kb(btns + ([nav] if nav else []) + [back_row("god_tickets")]))


def view_text(tk):
    hist = "\n\n".join(
        f"{'🛡' if m['sender'] == 'admin' else '👤'} <i>{m['created_at'][5:16]}</i>\n"
        f"{esc(m['text'] or '')}{(' 📎 ' + m['media_type']) if m['media_type'] else ''}"
        for m in ticket_messages(tk["id"], 12))
    return (f"🆘 <b>Обращение #{tk['id']}</b> · {TICKET_STATUSES[tk['status']]}\n"
            f"👤 {esc(tk.get('first_name') or '—')} {('@' + esc(tk['username'])) if tk.get('username') else ''} "
            f"· <code>{tk['user_id']}</code>\n{TICKET_CATEGORIES.get(tk['category'], '')}\n\n{hist}")


def view_kb(tk):
    i = tk["id"]
    return kb([[("💬 Ответить", f"god_tr_{i}")],
               [("🛠 В работу", f"god_ts_{i}_in_progress"), ("✅ Решено", f"god_ts_{i}_solved")],
               [("🔒 Закрыть", f"god_ts_{i}_closed")],
               [("👤 Профиль", f"god_u_{tk['user_id']}")], back_row("god_tickets")])


@router.callback_query(F.data.regexp(r"^god_tk_\d+$"))
async def view(callback: CallbackQuery, bot):
    tk = get_ticket(callback.data.rsplit("_", 1)[1])
    if not tk:
        await callback.answer("Не найдено", show_alert=True)
        return
    await callback.answer()
    for m in ticket_messages(tk["id"], 12):
        if m["file_id"] and m["sender"] == "user":
            try:
                await (bot.send_photo if m["media_type"] == "photo" else bot.send_video)(
                    callback.message.chat.id, m["file_id"])
            except Exception:
                pass
    await callback.message.answer(view_text(tk), reply_markup=view_kb(tk))


@router.callback_query(F.data.regexp(r"^god_ts_\d+_\w+$"))
async def set_status(callback: CallbackQuery):
    _, _, tid, status = callback.data.split("_", 3)
    status = status
    if status not in TICKET_STATUSES:
        await callback.answer()
        return
    set_ticket_status(int(tid), status)
    audit(callback, "ticket_status", f"ticket:{tid}", status)
    tk = get_ticket(tid)
    await callback.answer("Готово")
    await safe_edit(callback.message, view_text(tk), view_kb(tk))
    if status in ("solved", "closed"):
        lang = (get_user(tk["user_id"]) or {}).get("lang") or "ru"
        await botpool.notify_user(tk["user_id"], f"{t(lang, 'st_' + status)} · #{tk['id']}")


@router.callback_query(F.data.regexp(r"^god_tr_\d+$"))
async def reply_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.tk_reply)
    await state.update_data(tid=int(callback.data.rsplit("_", 1)[1]))
    await callback.answer()
    await callback.message.answer("Напиши ответ пользователю (можно с фото/видео). /cancel — отмена")


@router.message(S.tk_reply, F.text | F.photo | F.video)
async def reply_send(message: Message, state: FSMContext):
    d = await state.get_data()
    tk = get_ticket(d["tid"])
    await state.clear()
    text = message.text or message.caption or ""
    mt, fid = (("photo", message.photo[-1].file_id) if message.photo else
               ("video", message.video.file_id) if message.video else (None, None))
    add_ticket_message(tk["id"], "admin", text, admin_id=message.from_user.id, media_type=mt, file_id=fid)
    audit(message, "ticket_reply", f"ticket:{tk['id']}")
    lang = (get_user(tk["user_id"]) or {}).get("lang") or "ru"
    ok = await botpool.notify_user(tk["user_id"], t(lang, "support_reply", id=tk["id"], text=esc(text)))
    if fid and ok:
        bot = botpool.primary()
        try:
            await (bot.send_photo if mt == "photo" else bot.send_video)(tk["user_id"], fid)
        except Exception:
            pass
    await message.answer("✅ Ответ отправлен." if ok else
                         "⚠️ Ответ сохранён, но пользователь недоступен (остановил бота?).",
                         reply_markup=view_kb(get_ticket(tk["id"])))
