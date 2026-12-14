from datetime import datetime

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import DT_FMT, parse_dt, now_str
from database.referrals import (
    create_event,
    current_event,
    delete_event,
    event_stats,
    get_event,
    get_events,
    set_event_active,
)
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, kb, safe_edit

router = new_router()


def parse_user_date(text):
    text = text.strip()
    if text in ("-", ""):
        return None
    for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).strftime(DT_FMT)
        except ValueError:
            continue
    raise ValueError


def state_label(e, active_id):
    if not e["active"]:
        return "⚪️ выкл"
    now = now_str()
    if e["starts_at"] and e["starts_at"] > now:
        return "🕓 запланировано"
    if e["ends_at"] and e["ends_at"] < now:
        return "⌛ завершено"
    return "🔥 идёт" + (" (применяется)" if e["id"] == active_id else " (не применяется: есть больший)")


@router.callback_query(F.data == "god_events")
async def events_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    mult, active_id = current_event()
    rows = [[(f"{state_label(e, active_id)[:2]} #{e['id']} {e['title'][:28]} ×{e['referral_multiplier']:g}",
              f"god_ev_{e['id']}")] for e in get_events()[:20]]
    rows += [[("➕ Создать событие", "god_e_new")], back_row()]
    await safe_edit(
        callback.message,
        "🎉 <b>События</b>\n\nСобытие может усилить: рефералы, награды за фото/видео/задания, опыт, дать скидку на просмотр и разовый бонус.\n"
        "Если активны несколько событий, действует <b>одно — с наибольшим множителем</b> "
        "(множители не перемножаются). Время — по UTC.\n\n"
        f"Сейчас применяется: <b>×{mult:g}</b>", kb(rows))


def ev_text(e):
    _, active_id = current_event()
    st = event_stats(e["id"])
    return (f"🎉 <b>#{e['id']} {esc(e['title'])}</b>\n{state_label(e, active_id)} · множитель <b>×{e['referral_multiplier']:g}</b>\n"
            f"С: {e['starts_at'] or 'сразу'}\nДо: {e['ends_at'] or 'без окончания'} (UTC)\n"
            f"{esc(e.get('description') or '')}\n\n"
            f"📸 фото ×{e.get('mult_photo') or 1:g} · 🎬 видео ×{e.get('mult_video') or 1:g} · "
            f"📋 задания ×{e.get('mult_task') or 1:g} · ⭐ опыт ×{e.get('mult_xp') or 1:g}\n"
            f"🏷 скидка на просмотр: {e.get('view_discount') or 0}% · "
            f"🎁 бонус при первой активности: {e.get('bonus_nc') or 0} NC\n\n"
            f"👥 Приглашений: {st['referrals']} ({st['reg_nc']} NC)\n"
            f"🎯 Наград за активность: {st['activity_awards']} ({st['activity_nc']} NC)")


def ev_kb(e):
    return kb([[("🔴 Выключить" if e["active"] else "🟢 Включить", f"god_et_{e['id']}")],
               [("📸 Фото ×", f"god_evf_{e['id']}_mult_photo"), ("🎬 Видео ×", f"god_evf_{e['id']}_mult_video")],
               [("📋 Задания ×", f"god_evf_{e['id']}_mult_task"), ("⭐ Опыт ×", f"god_evf_{e['id']}_mult_xp")],
               [("🏷 Скидка %", f"god_evf_{e['id']}_view_discount"), ("🎁 Бонус NC", f"god_evf_{e['id']}_bonus_nc")],
               [("👥 Рефералы ×", f"god_evf_{e['id']}_referral_multiplier")],
               [("🗑 Удалить", f"god_ed_{e['id']}")], back_row("god_events")])


@router.callback_query(F.data.regexp(r"^god_ev_\d+$"))
async def ev_view(callback: CallbackQuery):
    e = get_event(callback.data.rsplit("_", 1)[1])
    await callback.answer()
    if e:
        await safe_edit(callback.message, ev_text(e), ev_kb(e))


@router.callback_query(F.data.regexp(r"^god_et_\d+$"))
async def ev_toggle(callback: CallbackQuery):
    e = get_event(callback.data.rsplit("_", 1)[1])
    set_event_active(e["id"], not e["active"])
    audit(callback, "event_toggle", f"event:{e['id']}", "off" if e["active"] else "on")
    await callback.answer("Готово")
    e = get_event(e["id"])
    await safe_edit(callback.message, ev_text(e), ev_kb(e))


@router.callback_query(F.data.regexp(r"^god_ed_\d+$"))
async def ev_del_ask(callback: CallbackQuery):
    await callback.answer()
    event_id = callback.data.rsplit("_", 1)[1]
    await callback.message.answer(f"Удалить событие #{event_id}?",
                                  reply_markup=confirm_kb(f"god_edy_{event_id}", "god_events", "🗑 Удалить"))


@router.callback_query(F.data.regexp(r"^god_edy_\d+$"))
async def ev_del(callback: CallbackQuery):
    event_id = callback.data.rsplit("_", 1)[1]
    delete_event(event_id)
    audit(callback, "event_delete", f"event:{event_id}")
    await callback.answer("Удалено", show_alert=True)
    await safe_edit(callback.message, "🗑 Событие удалено.", kb([back_row("god_events")]))


@router.callback_query(F.data == "god_e_new")
async def ev_new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.e_title)
    await callback.answer()
    await callback.message.answer("Название события, например: <code>🔥 NEXORA WEEKEND</code>")


@router.message(S.e_title, F.text)
async def ev_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text.strip()[:100])
    await state.set_state(S.e_mult)
    await message.answer("Множитель реферальных наград (от 1 до 100), например <code>2</code>:")


@router.message(S.e_mult, F.text)
async def ev_mult(message: Message, state: FSMContext):
    try:
        m = float(message.text.replace(",", "."))
        if not 1 <= m <= 100:
            raise ValueError
    except ValueError:
        await message.answer("⚠️ Число от 1 до 100.")
        return
    await state.update_data(mult=m)
    await state.set_state(S.e_start)
    await message.answer("Начало (UTC): <code>ДД.ММ.ГГГГ ЧЧ:ММ</code> или «-» — прямо сейчас:")


@router.message(S.e_start, F.text)
async def ev_start(message: Message, state: FSMContext):
    try:
        v = parse_user_date(message.text)
    except ValueError:
        await message.answer("⚠️ Формат: <code>25.12.2026 18:00</code> или «-».")
        return
    await state.update_data(starts=v)
    await state.set_state(S.e_end)
    await message.answer("Окончание (UTC) в том же формате или «-» — без окончания:")


@router.message(S.e_end, F.text)
async def ev_end(message: Message, state: FSMContext):
    try:
        v = parse_user_date(message.text)
    except ValueError:
        await message.answer("⚠️ Формат: <code>27.12.2026 23:59</code> или «-».")
        return
    d = await state.get_data()
    if v and d.get("starts") and v <= d["starts"]:
        await message.answer("⚠️ Окончание должно быть позже начала.")
        return
    await state.update_data(ends=v)
    await state.set_state(S.e_desc)
    await message.answer("Описание события (или «-»):")


@router.message(S.e_desc, F.text)
async def ev_desc(message: Message, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    desc = "" if message.text.strip() == "-" else message.text.strip()[:300]
    try:
        eid = create_event(d["title"], d["mult"], d.get("starts"), d.get("ends"), desc)
    except ValueError as e:
        await message.answer(f"⚠️ {esc(e)}")
        return
    audit(message, "event_create", f"event:{eid}", f"{d['title']} x{d['mult']}")
    e = get_event(eid)
    await message.answer("✅ Событие создано.\n\n" + ev_text(e), reply_markup=ev_kb(e))
