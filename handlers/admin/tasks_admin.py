from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import get_user
from database.tasks import (
    CHECK_MODES,
    TASK_TYPES,
    add_task,
    delete_task,
    get_submission,
    get_task,
    list_submissions,
    list_tasks,
    review_submission,
    submission_files,
    task_stats,
    update_task,
)
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, kb, safe_edit
from services import botpool

router = new_router()


@router.callback_query(F.data == "god_tasks")
async def tasks_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = [[(f"{'🟢' if t['active'] else '⚪️'} #{t['task_id']} {t['title'][:30]} +{t['reward']}",
              f"god_tv_{t['task_id']}")] for t in list_tasks(False)]
    rows.append([("➕ Создать задание", "god_t_new"), ("📸 Отчёты на проверке", "god_subs")])
    rows.append(back_row())
    await safe_edit(callback.message,
                    "📋 <b>Задания</b>\n\nЗадания сразу появляются у пользователей — править код не нужно.",
                    kb(rows))


def task_text(t):
    st = task_stats(t["task_id"])
    mode = CHECK_MODES.get(t["check_mode"], "") if t["task_type"] == "channel" else ""
    return (f"📋 <b>#{t['task_id']} {esc(t['title'])}</b>\n"
            f"{TASK_TYPES.get(t['task_type'], '')} {('· ' + mode) if mode else ''}\n"
            f"{'🟢 включено' if t['active'] else '⚪️ отключено'} · награда <b>{t['reward']} NC</b>"
            f"{(' · лимит ' + str(t['max_completions'])) if t['max_completions'] else ''}\n"
            + (f"📢 Канал: <code>{t['chat_id']}</code> {esc(t['chat_ref'])}\n" if t["task_type"] == "channel" else "")
            + (f"📝 {esc(t['description'])}\n" if t.get("description") else "")
            + f"\n✅ Выполнено: <b>{st['completed']}</b> (выплачено {st['paid']} NC)\n"
              f"⏳ На проверке: {st['pending']} · заявок на вступление: {st['join_requests']}")


def task_kb(t):
    return kb([[("🔴 Отключить" if t["active"] else "🟢 Включить", f"god_tt_{t['task_id']}")],
               [("✏️ Название", f"god_te_title_{t['task_id']}"), ("✏️ Награда", f"god_te_reward_{t['task_id']}")],
               [("✏️ Описание", f"god_te_description_{t['task_id']}"), ("✏️ Лимит", f"god_te_max_{t['task_id']}")],
               [("🗑 Удалить", f"god_td_{t['task_id']}")], back_row("god_tasks")])


@router.callback_query(F.data.regexp(r"^god_tv_\d+$"))
async def task_view(callback: CallbackQuery):
    t = get_task(callback.data.rsplit("_", 1)[1])
    await callback.answer()
    if t:
        await safe_edit(callback.message, task_text(t), task_kb(t))


@router.callback_query(F.data.regexp(r"^god_tt_\d+$"))
async def task_toggle(callback: CallbackQuery):
    t = get_task(callback.data.rsplit("_", 1)[1])
    update_task(t["task_id"], active=0 if t["active"] else 1)
    audit(callback, "task_toggle", f"task:{t['task_id']}", "off" if t["active"] else "on")
    await callback.answer("Готово")
    t = get_task(t["task_id"])
    await safe_edit(callback.message, task_text(t), task_kb(t))


@router.callback_query(F.data.regexp(r"^god_td_\d+$"))
async def task_del_ask(callback: CallbackQuery):
    tid = callback.data.rsplit("_", 1)[1]
    await callback.answer()
    await callback.message.answer(
        f"Удалить задание #{tid}? История выполнений и выданные NC сохранятся.",
        reply_markup=confirm_kb(f"god_tdy_{tid}", f"god_tv_{tid}", "🗑 Удалить"))


@router.callback_query(F.data.regexp(r"^god_tdy_\d+$"))
async def task_del(callback: CallbackQuery):
    delete_task(callback.data.rsplit("_", 1)[1])
    audit(callback, "task_delete", f"task:{callback.data.rsplit('_', 1)[1]}")
    await callback.answer("Удалено", show_alert=True)
    await safe_edit(callback.message, "🗑 Задание удалено.", kb([back_row("god_tasks")]))


# ---------- правка полей ----------

@router.callback_query(F.data.regexp(r"^god_te_\w+_\d+$"))
async def edit_start(callback: CallbackQuery, state: FSMContext):
    _, _, field, tid = callback.data.split("_")
    await state.set_state(S.t_edit)
    await state.update_data(field=field, tid=int(tid))
    await callback.answer()
    await callback.message.answer("Отправь новое значение (для описания «-» — очистить). /cancel — отмена")


@router.message(S.t_edit, F.text)
async def edit_finish(message: Message, state: FSMContext):
    d = await state.get_data()
    val = message.text.strip()
    try:
        if d["field"] in ("reward", "max"):
            v = int(val)
            if v < 0:
                raise ValueError
            update_task(d["tid"], **{"reward" if d["field"] == "reward" else "max_completions": v})
        elif d["field"] == "title":
            update_task(d["tid"], title=val[:120])
        else:
            update_task(d["tid"], description="" if val == "-" else val[:600])
    except ValueError:
        await message.answer("⚠️ Нужно целое число ≥ 0.")
        return
    audit(message, "task_edit", f"task:{d['tid']}", f"{d['field']}={val[:50]}")
    await state.clear()
    t = get_task(d["tid"])
    await message.answer("✅ Сохранено.\n\n" + task_text(t), reply_markup=task_kb(t))


# ---------- создание ----------

@router.callback_query(F.data == "god_t_new")
async def new_start(callback: CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message, "Какое задание создать?", kb([
        [("📢 Подписка на канал (проверка членства)", "god_tn_channel_member")],
        [("📢 Канал: достаточно заявки на вступление", "god_tn_channel_request")],
        [("📸 Задание со скриншотом (ручная проверка)", "god_tn_proof_member")],
        back_row("god_tasks")]))


@router.callback_query(F.data.regexp(r"^god_tn_\w+_\w+$"))
async def new_type(callback: CallbackQuery, state: FSMContext):
    _, _, ttype, mode = callback.data.split("_")
    await state.set_state(S.t_title)
    await state.update_data(ttype=ttype, mode=mode)
    await callback.answer()
    await callback.message.answer("Название задания (его увидят пользователи):")


@router.message(S.t_title, F.text)
async def new_title(message: Message, state: FSMContext):
    d = await state.get_data()
    await state.update_data(title=message.text.strip()[:120])
    if d["ttype"] == "channel":
        await state.set_state(S.t_chat)
        await message.answer(
            "Укажи канал: <code>@username</code>, ссылку t.me/… или числовой ID (<code>-100…</code>).\n"
            "Бот должен быть <b>администратором</b> канала (для проверки подписки и ссылок-заявок).")
    else:
        await state.set_state(S.t_desc)
        await message.answer("Опиши, что нужно сделать (например: «Напиши комментарий про Nexora в TikTok…»):")


@router.message(S.t_chat, F.text)
async def new_chat(message: Message, bot, state: FSMContext):
    raw = message.text.strip()
    ref = raw
    if "t.me/" in raw and "/+" not in raw and "joinchat" not in raw:
        ref = "@" + raw.split("t.me/")[1].split("/")[0].split("?")[0]
    target = int(ref) if ref.lstrip("-").isdigit() else ref
    try:
        chat = await bot.get_chat(target)
        me = await bot.get_chat_member(chat.id, bot.id)
        if me.status not in ("administrator", "creator"):
            raise ValueError("бот не администратор")
    except Exception as e:
        await message.answer(f"⚠️ Не получилось: {esc(e)}\nДобавь бота администратором канала и пришли снова.")
        return
    await state.update_data(chat_id=chat.id, chat_ref=("@" + chat.username) if chat.username else "")
    await state.set_state(S.t_reward)
    await message.answer(f"✅ Канал найден: <b>{esc(chat.title)}</b>\n\nНаграда в NC (целое число):")


@router.message(S.t_reward, F.text)
async def new_reward(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("⚠️ Нужно целое число.")
        return
    await state.update_data(reward=int(message.text.strip()))
    d = await state.get_data()
    if d["ttype"] == "channel":
        await state.set_state(S.t_desc)
        await message.answer("Описание (необязательно, «-» — пропустить):")
    else:
        await _create(message, state)


@router.message(S.t_desc, F.text)
async def new_desc(message: Message, state: FSMContext):
    d = await state.get_data()
    desc = "" if message.text.strip() == "-" else message.text.strip()[:600]
    await state.update_data(description=desc)
    if "reward" not in d:
        await state.set_state(S.t_reward)
        await message.answer("Награда в NC (целое число):")
    else:
        await _create(message, state)


async def _create(message, state):
    d = await state.get_data()
    await state.clear()
    tid = add_task(d["title"], d["ttype"], d.get("chat_id", 0), d.get("chat_ref", ""), d["reward"],
                   d.get("description", ""), d["mode"] if d["ttype"] == "channel" else "member")
    audit(message, "task_create", f"task:{tid}", d["title"][:60])
    t = get_task(tid)
    await message.answer("✅ Задание создано и уже доступно пользователям.\n\n" + task_text(t),
                         reply_markup=task_kb(t))


# ---------- отчёты со скриншотами ----------

@router.callback_query(F.data == "god_subs")
async def subs(callback: CallbackQuery):
    rows = list_submissions("pending", 10)
    await callback.answer()
    btns = [[(f"#{s['id']} · {s['title'][:25]} · {s['first_name'] or s['user_id']}", f"god_sv_{s['id']}")]
            for s in rows]
    await safe_edit(callback.message, "📸 <b>Отчёты на проверке</b>" + ("" if rows else "\n\nНет."),
                    kb(btns + [back_row("god_tasks")]))


@router.callback_query(F.data.regexp(r"^god_sv_\d+$"))
async def sub_view(callback: CallbackQuery, bot):
    from handlers.tasks import notify_submission
    await callback.answer()
    s = get_submission(int(callback.data.rsplit("_", 1)[1]))
    if s and s["status"] == "pending":
        await notify_submission(s["id"])


async def _finish(callback, sub_id, approve, note=""):
    res = review_submission(sub_id, callback.from_user.id, approve, note)
    audit(callback, "task_review", f"sub:{sub_id}", "approve" if approve else "reject",
          "ok" if res["ok"] else res.get("error", "fail"))
    if not res["ok"]:
        await callback.answer("Уже обработано или задание недоступно.", show_alert=True)
        return False
    sub = get_submission(sub_id)
    lang = (get_user(res["user_id"]) or {}).get("lang") or "ru"
    from services.i18n import t
    if approve:
        text = t(lang, "proof_approved", title=esc(sub["title"]), reward=res["reward"])
    else:
        text = t(lang, "proof_rejected", title=esc(sub["title"]),
                 note=t(lang, "note_line", note=esc(note)) if note else "")
    await botpool.notify_user(res["user_id"], text)
    return True


@router.callback_query(F.data.regexp(r"^tsub_ok_\d+$"))
async def sub_ok(callback: CallbackQuery):
    if await _finish(callback, int(callback.data.rsplit("_", 1)[1]), True):
        await callback.answer("✅ Принято")
        await safe_edit(callback.message, callback.message.html_text + "\n\n✅ <b>Принято</b>")


@router.callback_query(F.data.regexp(r"^tsub_no_\d+$"))
async def sub_no(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.sub_note)
    await state.update_data(sub_id=int(callback.data.rsplit("_", 1)[1]), msg_id=callback.message.message_id,
                            chat_id=callback.message.chat.id)
    await callback.answer()
    await callback.message.answer("Причина отказа (увидит пользователь). «-» — без комментария. /cancel — отмена")


@router.message(S.sub_note, F.text)
async def sub_no_note(message: Message, bot, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    note = "" if message.text.strip() == "-" else message.text.strip()[:300]

    class _C:      # минимальная обёртка для _finish
        from_user = message.from_user

        async def answer(self, *a, **k):
            await message.answer("Уже обработано или недоступно.")
    if await _finish(_C(), d["sub_id"], False, note):
        await message.answer("❌ Отчёт отклонён, пользователь уведомлён.")
