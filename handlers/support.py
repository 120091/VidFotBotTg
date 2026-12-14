from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.social import (
    TICKET_CATEGORIES,
    add_ticket_message,
    create_ticket,
    get_ticket,
    list_tickets,
    ticket_messages,
)
from handlers.common import esc, kb, menu_btn
from services import botpool
from services.i18n import t

router = Router()


class SupportState(StatesGroup):
    writing = State()
    reply = State()


def extract(message: Message):
    """(текст, тип медиа, file_id)"""
    text = message.text or message.caption or ""
    if message.photo:
        return text, "photo", message.photo[-1].file_id
    if message.video:
        return text, "video", message.video.file_id
    return text, None, None


async def alert_admins(ticket_id, text="🆕 Новое обращение"):
    t_ = get_ticket(ticket_id)
    who = f"{esc(t_.get('first_name') or '—')} (@{esc(t_['username'])})" if t_.get("username") \
        else esc(t_.get("first_name") or "—")
    await botpool.notify_admins(
        f"{text} <b>#{ticket_id}</b>\n👤 {who} · ID <code>{t_['user_id']}</code>\n"
        f"📂 {TICKET_CATEGORIES.get(t_['category'], '')}\n\n{esc(t_['subject'])}",
        reply_markup=kb([[("📨 Открыть", f"god_tk_{ticket_id}")]]))


@router.message(menu_btn("btn_support"))
async def support(message: Message, lang: str, state: FSMContext):
    await state.clear()
    await message.answer(t(lang, "support_page2"),
                         reply_markup=kb([[(t(lang, "btn_support_write"), "sup_write")]]))


@router.message(Command("support"))
async def support_cmd(message: Message, lang: str, state: FSMContext):
    await support(message, lang, state)


@router.callback_query(F.data == "sup_write")
async def sup_write(callback: CallbackQuery, lang: str, state: FSMContext):
    await state.set_state(SupportState.writing)
    await state.update_data(category="other")
    await callback.answer()
    await callback.message.answer(t(lang, "support_write"))


@router.callback_query(F.data == "sup_new")
async def new_ticket(callback: CallbackQuery, lang: str):
    await callback.answer()
    cats = [(t(lang, f"cat_{c}"), f"sup_cat_{c}") for c in TICKET_CATEGORIES]
    await callback.message.answer(t(lang, "support_choose_cat"),
                                  reply_markup=kb([cats[i:i + 2] for i in range(0, len(cats), 2)]))


@router.callback_query(F.data.startswith("sup_cat_"))
async def pick_cat(callback: CallbackQuery, lang: str, state: FSMContext):
    cat = callback.data.rsplit("_", 1)[1]
    if cat not in TICKET_CATEGORIES:
        await callback.answer()
        return
    await state.set_state(SupportState.writing)
    await state.update_data(category=cat)
    await callback.answer()
    await callback.message.answer(t(lang, "support_write"))


@router.message(SupportState.writing, F.text | F.photo | F.video)
async def write_ticket(message: Message, lang: str, state: FSMContext):
    data = await state.get_data()
    text, mt, fid = extract(message)
    if not text and not fid:
        return
    await state.clear()
    tid = create_ticket(message.from_user.id, data.get("category", "other"), text, mt, fid)
    await message.answer(t(lang, "support_created", id=tid))
    await alert_admins(tid)


def _status(lang, st):
    return t(lang, f"st_{st}")


@router.callback_query(F.data == "sup_list")
async def my_tickets(callback: CallbackQuery, lang: str):
    rows = list_tickets(user_id=callback.from_user.id, limit=10)
    await callback.answer()
    if not rows:
        await callback.message.answer(t(lang, "support_empty"))
        return
    await callback.message.answer(t(lang, "support_my"), reply_markup=kb([
        [(f"#{r['id']} · {_status(lang, r['status'])} · {r['subject'][:25]}", f"sup_view_{r['id']}")]
        for r in rows]))


@router.callback_query(F.data.regexp(r"^sup_view_\d+$"))
async def view_ticket(callback: CallbackQuery, lang: str):
    tk = get_ticket(int(callback.data.rsplit("_", 1)[1]))
    if not tk or tk["user_id"] != callback.from_user.id:
        await callback.answer("⛔", show_alert=True)
        return
    hist = "\n".join(
        f"<b>{t(lang, 'who_admin' if m['sender'] == 'admin' else 'who_user')}:</b> "
        f"{esc(m['text'] or ('📎 ' + (m['media_type'] or '')))}"
        for m in ticket_messages(tk["id"], 10))
    await callback.answer()
    rows = [] if tk["status"] == "closed" else [[(t(lang, "btn_ticket_reply"), f"sup_reply_{tk['id']}")]]
    await callback.message.answer(
        t(lang, "ticket_view", id=tk["id"], status=_status(lang, tk["status"]),
          cat=t(lang, f"cat_{tk['category']}"), history=hist),
        reply_markup=kb(rows) if rows else None)


@router.callback_query(F.data.regexp(r"^sup_reply_\d+$"))
async def reply_start(callback: CallbackQuery, lang: str, state: FSMContext):
    tk = get_ticket(int(callback.data.rsplit("_", 1)[1]))
    if not tk or tk["user_id"] != callback.from_user.id:
        await callback.answer("⛔", show_alert=True)
        return
    if tk["status"] == "closed":
        await callback.answer(t(lang, "ticket_closed"), show_alert=True)
        return
    await state.set_state(SupportState.reply)
    await state.update_data(ticket_id=tk["id"])
    await callback.answer()
    await callback.message.answer(t(lang, "support_write"))


@router.message(SupportState.reply, F.text | F.photo | F.video)
async def reply_finish(message: Message, lang: str, state: FSMContext):
    data = await state.get_data()
    tk = get_ticket(data.get("ticket_id"))
    await state.clear()
    if not tk or tk["user_id"] != message.from_user.id:
        return
    text, mt, fid = extract(message)
    if add_ticket_message(tk["id"], "user", text, media_type=mt, file_id=fid) is None:
        await message.answer(t(lang, "ticket_closed"))
        return
    await message.answer(t(lang, "support_added"))
    await alert_admins(tk["id"], "💬 Новое сообщение в обращении")
