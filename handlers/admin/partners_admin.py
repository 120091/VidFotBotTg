"""GOD PANEL: зеркала (отключить/включить/удалить) и автоматические рассылки."""
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import autopost as AP
from database import partners as P
from database.db import get_setting
from handlers.admin.base import S, audit, back_row, new_router
from handlers.common import esc, kb, safe_edit
from services import autopost as APS, botpool

router = new_router()
STATE = {"active": "🟢", "paused": "⏸", "error": "⚠️"}


# ---------------- зеркала ----------------
@router.callback_query(F.data == "god_pbots")
async def pbots(callback: CallbackQuery, state: FSMContext):
    """Старый вход из системного меню перенаправлен в новый единый реестр."""
    await state.clear()
    await callback.answer()
    from handlers.admin.mirrors_admin import dashboard
    await dashboard(callback.message, 0)

async def _card(b):
    st = P.stats(b["bot_id"])
    from services.modgroups import main as main_group
    group = main_group()
    group_name = f"<code>{group}</code>" if group else "не задана"
    actual = "не проверено"
    try:
        primary = botpool.primary()
        if primary and group:
            chat = await primary.get_chat(group)
            group_name = f"{esc(getattr(chat, 'title', '') or 'группа')} · <code>{group}</code>"
            member = await primary.get_chat_member(group, int(b["bot_id"]))
            present = member.status in ("creator", "administrator", "member")
            P.set_in_group(b["bot_id"], present)
            actual = "есть ✅" if present else f"нет ({member.status}) ⚠️"
        elif not group:
            actual = "основная группа не задана ⚠️"
    except Exception:
        actual = "нет доступа / группа недоступна ⚠️"
    # Reload the flag so the card shows the result of the live membership check.
    b = P.get_bot(b["bot_id"]) or b
    return (f"🪞 <b>NEXORA MIRROR · @{esc(b.get('username') or b['bot_id'])}</b>\n"
            f"Состояние: {STATE.get(b['status'], '▫️')} <b>{esc(b['status'])}</b>\n"
            f"Владелец: <code>{b['owner_id']}</code> · ID бота: <code>{b['bot_id']}</code>\n"
            f"Группа-источник архива: {group_name}\n"
            f"Доступ зеркала к группе: <b>{actual}</b>\n"
            f"Пользователей: <b>{st['users']}</b> · просмотров: <b>{st['views']}</b>\n"
            f"Последний отклик: {b.get('last_poll') or '—'} UTC\n"
            + (f"⚠️ {esc(b['last_error'])}" if b.get("last_error") else ""))

@router.callback_query(F.data.regexp(r"^god_pb_\d+$"))
async def pbot_view(callback: CallbackQuery):
    await callback.answer()
    await _pbot_render(callback.message, callback.data.rsplit("_", 1)[1])


async def _pbot_render(message, bot_id):
    b = P.get_bot(bot_id)
    if not b or b["status"] == "deleted":
        return await safe_edit(message, "Зеркало удалено.", kb([back_row("god_pbots")]))
    bid = b["bot_id"]
    invite = f"https://t.me/{b['username']}?startgroup=true" if b.get("username") else ""
    rows = [[("⏸ Отключить" if b["status"] == "active" else "▶️ Включить", f"god_pbt_{bid}"),
             ("🗑 Удалить", f"god_pbd_{bid}")],
            [("🔄 Проверить доступ", f"god_pbg_{bid}")]]
    if invite:
        rows.append([("➕ Добавить бота в группу", invite)])
    rows += [[("🧹 Очистить кэш файлов", f"god_pbc_{bid}"),
              ("⬅️ Реестр", "god_mirrors")]]
    await safe_edit(message, await _card(b), kb(rows))


@router.callback_query(F.data.regexp(r"^god_pbg_\d+$"))
async def pbot_group_check(callback: CallbackQuery):
    bid = int(callback.data.rsplit("_", 1)[1])
    b = P.get_bot(bid)
    group = int(get_setting("mod_chat_id") or 0)
    primary = botpool.primary()
    if not b or not group or not primary:
        return await callback.answer("Не задана группа или основной бот недоступен", show_alert=True)
    try:
        member = await primary.get_chat_member(group, bid)
        present = member.status in ("creator", "administrator", "member")
        P.set_in_group(bid, present)
        await callback.answer("Доступ подтверждён" if present else f"Статус: {member.status}",
                              show_alert=not present)
    except Exception:
        P.set_in_group(bid, False)
        await callback.answer("Бот не найден в архивной группе или у основного бота нет доступа",
                              show_alert=True)
    await _pbot_render(callback.message, bid)


@router.callback_query(F.data.regexp(r"^god_pbc_\d+$"))
async def pbot_cache_clear(callback: CallbackQuery):
    bid = int(callback.data.rsplit("_", 1)[1])
    P.clear_file_cache(bid)
    audit(callback, "partner_cache_clear", str(bid))
    await callback.answer("Кэш очищен")
    await _pbot_render(callback.message, bid)


@router.callback_query(F.data.regexp(r"^god_pbt_\d+$"))
async def pbot_toggle(callback: CallbackQuery):
    b = P.get_bot(callback.data.rsplit("_", 1)[1])
    if not b or b["status"] == "deleted":
        return await callback.answer("Нет такого", show_alert=True)
    if b["status"] == "active":
        new_status = "paused"
    else:
        group = int(get_setting("mod_chat_id") or 0)
        primary = botpool.primary()
        try:
            member = await primary.get_chat_member(group, int(b["bot_id"])) if primary and group else None
        except Exception:
            member = None
        if not member or member.status not in ("creator", "administrator", "member"):
            return await callback.answer("Сначала добавь зеркало в основную группу архива и проверь доступ", show_alert=True)
        P.set_in_group(b["bot_id"], True)
        new_status = "active"
    P.set_status(b["bot_id"], new_status)
    audit(callback, "partner_toggle", str(b["bot_id"]), new_status)
    await callback.answer("Готово: изменения вступят в силу в течение 20 секунд")
    await _pbot_render(callback.message, b["bot_id"])


@router.callback_query(F.data.regexp(r"^god_pbd_\d+$"))
async def pbot_del(callback: CallbackQuery):
    bid = callback.data.rsplit("_", 1)[1]
    await callback.answer()
    await safe_edit(callback.message, "🗑 Удалить зеркало? Оно перестанет работать, токен будет стёрт из базы. "
                                      "Пользователи и баланс сохранятся.",
                    kb([[("🗑 Да, удалить", f"god_pby_{bid}"), ("✖️ Нет", f"god_pb_{bid}")]]))


@router.callback_query(F.data.regexp(r"^god_pby_\d+$"))
async def pbot_del_yes(callback: CallbackQuery):
    bid = callback.data.rsplit("_", 1)[1]
    P.wipe(bid)
    audit(callback, "partner_delete", bid)
    await callback.answer("Удалено")
    await safe_edit(callback.message, "✅ Зеркало удалено и остановлено.", kb([back_row("god_pbots")]))


# ---------------- авторассылки ----------------
def _hours(p):
    return AP.schedule_text(p)


@router.callback_query(F.data == "god_ap")
async def ap_list(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await _ap_render(callback.message)


async def _ap_render(message):
    rows = [[(f"{'🟢' if p['active'] else '⚪'} {p['title']}", f"god_apv_{p['id']}")] for p in AP.list_all()]
    rows.append([("➕ Из шаблона", "god_apn")])
    rows.append(back_row("god_home_2"))
    await safe_edit(message,
                    "🤖 <b>Автоматические рассылки</b>\n\nПосты, которые бот сам отправляет по расписанию "
                    "выбранной аудитории. Включи нужные — остальное бот сделает сам.", kb(rows))


@router.callback_query(F.data == "god_apn")
async def ap_new(callback: CallbackQuery):
    await callback.answer()
    rows = [[(t[0], f"god_apc_{k}")] for k, t in AP.TEMPLATES.items()]
    rows.append(back_row("god_ap"))
    await safe_edit(callback.message, "Выбери шаблон — потом всё можно изменить:", kb(rows))


@router.callback_query(F.data.startswith("god_apc_"))
async def ap_create(callback: CallbackQuery, state: FSMContext):
    key = callback.data[8:]
    t = AP.TEMPLATES.get(key)
    if not t:
        return await callback.answer()
    title, text, btn, seg, every, at, needs_url = t
    pid = AP.create(title, text, btn, "", seg, every, at if not every else -1, 0)
    audit(callback, "autopost_create", str(pid))
    await callback.answer()
    if needs_url:
        await state.set_state(S.ap_edit)
        await state.update_data(ap=pid, field="button_url")
        return await callback.message.answer("🔗 Пришли ссылку для кнопки (например, на твой канал):")
    await _view(callback.message, pid)


async def _view(message, pid, edit=True):
    p = AP.get(pid)
    if not p:
        return
    text = (f"🤖 <b>{esc(p['title'])}</b> · {'🟢 включена' if p['active'] else '⚪ выключена'}\n\n"
            f"{p['text']}\n\n"
            f"🔘 Кнопка: {esc(p['button_text']) or '—'} {esc(p['button_url'])}\n"
            f"👥 Аудитория: {AP.SEGMENTS[p['segment']]}\n🕒 Расписание: {_hours(p)}\n"
            f"📬 Отправлено всего: {p['sent_total']} · последний запуск: {p['last_run'] or '—'}")
    markup = kb([
        [("⏸ Выключить" if p["active"] else "▶️ Включить", f"god_apt_{pid}"),
         ("🧪 Тест мне", f"god_apx_{pid}")],
        [("📤 Отправить сейчас", f"god_aps_{pid}")],
        [("✏️ Текст", f"god_ape_{pid}_text"), ("🔘 Кнопка", f"god_ape_{pid}_button_text"),
         ("🔗 Ссылка", f"god_ape_{pid}_button_url")],
        [("👥 Аудитория", f"god_apg_{pid}"), ("🕒 Расписание", f"god_apk_{pid}")],
        [("🗑 Удалить", f"god_apd_{pid}"), ("⬅️ К списку", "god_ap")]])
    if edit:
        await safe_edit(message, text, markup)
    else:
        await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.regexp(r"^god_apv_\d+$"))
async def ap_view(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await _view(callback.message, int(callback.data.rsplit("_", 1)[1]))


@router.callback_query(F.data.regexp(r"^god_apt_\d+$"))
async def ap_toggle(callback: CallbackQuery):
    pid = int(callback.data.rsplit("_", 1)[1])
    p = AP.get(pid)
    if p:
        if not p["active"] and AP.schedule_text(p).startswith("не задано"):
            return await callback.answer("Сначала задай расписание", show_alert=True)
        AP.update(pid, active=0 if p["active"] else 1)
        audit(callback, "autopost_toggle", str(pid))
    await callback.answer()
    await _view(callback.message, pid)


@router.callback_query(F.data.regexp(r"^god_apx_\d+$"))
async def ap_test(callback: CallbackQuery):
    p = AP.get(int(callback.data.rsplit("_", 1)[1]))
    ok = await APS.send_test(p, callback.from_user.id) if p else False
    await callback.answer("Отправлено тебе" if ok else "Не удалось отправить", show_alert=not ok)


@router.callback_query(F.data.regexp(r"^god_aps_\d+$"))
async def ap_now(callback: CallbackQuery):
    pid = int(callback.data.rsplit("_", 1)[1])
    p = AP.get(pid)
    if not p:
        return await callback.answer()
    n = len(AP.audience(p["segment"]))
    await callback.answer()
    await safe_edit(callback.message, f"📤 Отправить «{esc(p['title'])}» сейчас? Получателей: <b>{n}</b>.",
                    kb([[("✅ Отправить", f"god_apy_{pid}"), ("✖️ Нет", f"god_apv_{pid}")]]))


@router.callback_query(F.data.regexp(r"^god_apy_\d+$"))
async def ap_now_yes(callback: CallbackQuery):
    import asyncio
    pid = int(callback.data.rsplit("_", 1)[1])
    audit(callback, "autopost_send", str(pid))
    asyncio.create_task(APS.run(pid))
    await callback.answer("Рассылка пошла", show_alert=True)
    await _view(callback.message, pid)


@router.callback_query(F.data.regexp(r"^god_ape_\d+_[a-z_]+$"))
async def ap_edit_start(callback: CallbackQuery, state: FSMContext):
    _, _, pid, field = callback.data.split("_", 3)
    await state.set_state(S.ap_edit)
    await state.update_data(ap=int(pid), field=field)
    await callback.answer()
    hint = {"text": "новый текст (можно HTML: <b>жирный</b>)", "button_text": "текст кнопки (или «-» убрать)",
            "button_url": "ссылку https://… (или «-» убрать)"}[field]
    await callback.message.answer(f"✏️ Пришли {hint}.")


@router.message(S.ap_edit, F.text)
async def ap_edit_save(message: Message, state: FSMContext):
    d = await state.get_data()
    pid, field, val = d["ap"], d["field"], message.text.strip()
    if val == "-" and field != "text":
        val = ""
    if field == "button_url" and val and not val.startswith(("https://", "http://", "tg://")):
        return await message.answer("⚠️ Ссылка должна начинаться с https://")
    AP.update(pid, **{field: (message.html_text if message.entities else message.text) if field == "text" else val})
    if field == "button_url" and val and not (AP.get(pid)["button_text"]):
        AP.update(pid, button_text="📢 Открыть")
    audit(message, "autopost_edit", str(pid), field)
    await state.clear()
    await _view(message, pid, edit=False)


@router.callback_query(F.data.regexp(r"^god_apg_\d+$"))
async def ap_seg(callback: CallbackQuery):
    pid = callback.data.rsplit("_", 1)[1]
    await callback.answer()
    rows = [[(f"{label} ({len(AP.audience(k))})", f"god_aps2_{pid}_{k}")] for k, label in AP.SEGMENTS.items()]
    rows.append([("⬅️ Назад", f"god_apv_{pid}")])
    await safe_edit(callback.message, "👥 Кому отправлять:", kb(rows))


@router.callback_query(F.data.regexp(r"^god_aps2_\d+_[a-z0-9]+$"))
async def ap_seg_set(callback: CallbackQuery):
    _, _, pid, seg = callback.data.split("_")
    if seg in AP.SEGMENTS:
        AP.update(int(pid), segment=seg)
    await callback.answer("Сохранено")
    await _view(callback.message, int(pid))


@router.callback_query(F.data.regexp(r"^god_apk_\d+$"))
async def ap_sched(callback: CallbackQuery):
    pid = callback.data.rsplit("_", 1)[1]
    await callback.answer()
    opts = [("Каждый день 09:00", "d9"), ("Каждый день 12:00", "d12"), ("Каждый день 18:00", "d18"),
            ("Каждый день 21:00", "d21"), ("Каждые 6 ч", "h6"), ("Каждые 12 ч", "h12"),
            ("Раз в 3 дня", "h72"), ("Раз в неделю", "h168"), ("Только вручную", "off")]
    rows = [[(l, f"god_apk2_{pid}_{c}")] for l, c in opts]
    rows.append([("⬅️ Назад", f"god_apv_{pid}")])
    await safe_edit(callback.message, "🕒 Расписание (время UTC; Омск = UTC+6):", kb(rows))


@router.callback_query(F.data.regexp(r"^god_apk2_\d+_[a-z0-9]+$"))
async def ap_sched_set(callback: CallbackQuery):
    _, _, pid, code = callback.data.split("_")
    if code.startswith("d"):
        AP.update(int(pid), at_hour=int(code[1:]), every_hours=0)
    elif code.startswith("h"):
        AP.update(int(pid), every_hours=int(code[1:]), at_hour=-1)
    else:
        AP.update(int(pid), every_hours=0, at_hour=-1, active=0)
    await callback.answer("Сохранено")
    await _view(callback.message, int(pid))


@router.callback_query(F.data.regexp(r"^god_apd_\d+$"))
async def ap_del(callback: CallbackQuery):
    pid = callback.data.rsplit("_", 1)[1]
    await callback.answer()
    await safe_edit(callback.message, "🗑 Удалить рассылку?",
                    kb([[("🗑 Да", f"god_apdy_{pid}"), ("✖️ Нет", f"god_apv_{pid}")]]))


@router.callback_query(F.data.regexp(r"^god_apdy_\d+$"))
async def ap_del_yes(callback: CallbackQuery):
    AP.delete(int(callback.data.rsplit("_", 1)[1]))
    audit(callback, "autopost_delete", callback.data)
    await callback.answer("Удалено")
    await _ap_render(callback.message)
