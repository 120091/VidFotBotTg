"""Задания для пользователей: подписка на каналы и задания со скриншотами."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    ChatJoinRequest,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

from database.db import get_balance, get_setting, get_user
from database.tasks import (
    MAX_PROOF_FILES,
    add_submission_file,
    cancel_submission,
    chat_has_task,
    complete_task,
    completed_task_ids,
    get_submission,
    get_task,
    has_join_request,
    list_tasks,
    save_join_request,
    start_submission,
    submission_files,
    submit_submission,
    update_task,
    user_submission_statuses,
)
from handlers.common import esc, kb, menu_btn
from services import botpool
from services.i18n import t
from services.stickers import send_sticker

router = Router()


class ProofState(StatesGroup):
    collecting = State()


def _desc(task):
    return esc(task["description"]) + "\n\n" if task.get("description") else ""


@router.message(menu_btn("btn_tasks"))
async def tasks_menu(message: Message, lang: str, state: FSMContext):
    await state.clear()
    await show_tasks(message, message.from_user.id, lang)


async def show_tasks(message, uid, lang):
    if not get_setting("tasks_enabled"):
        await message.answer(t(lang, "tasks_off"))
        return
    tasks = list_tasks(True)
    if not tasks:
        await message.answer(t(lang, "tasks_empty"))
        return
    done = completed_task_ids(uid)
    subs = user_submission_statuses(uid)
    rows = []
    for tk in tasks:
        mark = "✅ " if tk["task_id"] in done else ("⏳ " if subs.get(tk["task_id"]) == "pending" else "")
        icon = "📢" if tk["task_type"] == "channel" else "📸"
        rows.append([(f"{mark}{icon} {tk['title'][:40]} +{tk['reward']} NC", f"task_open_{tk['task_id']}")])
    n_done = sum(1 for tk in tasks if tk["task_id"] in done)
    await message.answer(t(lang, "tasks_title", done=n_done, total=len(tasks)), reply_markup=kb(rows))


async def channel_link(bot, task):
    if task.get("invite_link"):
        return task["invite_link"]
    ref = (task.get("chat_ref") or "").strip()
    if ref.startswith("http"):
        return ref
    if ref.lstrip("@") and not ref.lstrip("@").lstrip("-").isdigit():
        return f"https://t.me/{ref.lstrip('@')}"
    invite = await bot.create_chat_invite_link(
        chat_id=task["chat_id"], creates_join_request=task["check_mode"] == "request",
        name=f"Nexora task {task['task_id']}")
    update_task(task["task_id"], invite_link=invite.invite_link)
    return invite.invite_link


async def is_member(bot, chat_id, uid):
    try:
        m = await bot.get_chat_member(chat_id=chat_id, user_id=uid)
    except Exception:
        return False
    if m.status in ("creator", "administrator", "member"):
        return True
    return m.status == "restricted" and bool(getattr(m, "is_member", False))


@router.callback_query(F.data.regexp(r"^task_open_\d+$"))
async def open_task(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    task = get_task(callback.data.rsplit("_", 1)[1])
    if not get_setting("tasks_enabled"):
        await callback.answer(t(lang, "tasks_off"), show_alert=True)
        return
    if not task or not task["active"]:
        await callback.answer(t(lang, "task_unavail"), show_alert=True)
        return
    if task["task_id"] in completed_task_ids(uid):
        await callback.answer(t(lang, "task_already"), show_alert=True)
        return
    await callback.answer()

    if task["task_type"] == "proof":
        st = user_submission_statuses(uid).get(task["task_id"])
        if st == "pending":
            await callback.message.answer(t(lang, "proof_pending"))
            return
        await callback.message.answer(
            t(lang, "task_proof", title=esc(task["title"]), desc=_desc(task),
              reward=task["reward"], max=MAX_PROOF_FILES),
            reply_markup=kb([[(t(lang, "btn_proof_start"), f"task_proof_{task['task_id']}")]]))
        return

    try:
        link = await channel_link(bot, task)
    except Exception:
        await callback.message.answer(t(lang, "error"))
        return
    hint = t(lang, "task_request_hint") if task["check_mode"] == "request" else ""
    await callback.message.answer(
        t(lang, "task_channel", title=esc(task["title"]), desc=_desc(task),
          reward=task["reward"], hint=hint),
        reply_markup=kb([[(t(lang, "btn_open_channel"), link)],
                         [(t(lang, "btn_check"), f"task_check_{task['task_id']}")]]))


@router.callback_query(F.data.regexp(r"^task_check_\d+$"))
async def check_task(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    task = get_task(callback.data.rsplit("_", 1)[1])
    if not task or not task["active"] or task["task_type"] != "channel":
        await callback.answer(t(lang, "task_unavail"), show_alert=True)
        return
    if task["task_id"] in completed_task_ids(uid):
        await callback.answer(t(lang, "task_already"), show_alert=True)
        return
    ok = await is_member(bot, task["chat_id"], uid)
    if not ok and task["check_mode"] == "request":
        ok = has_join_request(task["chat_id"], uid)
    if not ok:
        await callback.answer(t(lang, "task_not_member"), show_alert=True)
        return
    reward = complete_task(uid, task["task_id"])
    if reward is None:
        await callback.answer(t(lang, "task_limit"), show_alert=True)
        return
    await callback.answer("✅")
    await callback.message.answer(t(lang, "task_ok", reward=reward, balance=get_balance(uid)))
    await send_sticker(bot, uid, "reward")


@router.chat_join_request()
async def join_request(event: ChatJoinRequest):
    if chat_has_task(event.chat.id):
        save_join_request(event.chat.id, event.from_user.id)


# ---------- задания со скриншотами ----------

@router.callback_query(F.data.regexp(r"^task_proof_\d+$"))
async def proof_start(callback: CallbackQuery, lang: str, state: FSMContext):
    sub_id, reason = start_submission(int(callback.data.rsplit("_", 1)[1]), callback.from_user.id)
    if sub_id is None:
        key = {"done": "task_already", "pending": "proof_pending",
               "approved": "task_already"}.get(reason, "task_unavail")
        await callback.answer(t(lang, key), show_alert=True)
        return
    await state.set_state(ProofState.collecting)
    await state.update_data(sub_id=sub_id)
    await callback.answer()
    await callback.message.answer(
        t(lang, "proof_send"), reply_markup=kb([
            [(t(lang, "btn_proof_submit"), "proof_submit")],
            [(t(lang, "btn_cancel"), "proof_cancel")]]))


@router.message(ProofState.collecting, F.photo | F.video)
async def proof_file(message: Message, lang: str, state: FSMContext):
    sub_id = (await state.get_data()).get("sub_id")
    ft, fid = ("photo", message.photo[-1].file_id) if message.photo else ("video", message.video.file_id)
    n = add_submission_file(sub_id, fid, ft)
    if n is None:
        await message.answer(t(lang, "proof_full"))
    elif not message.media_group_id or n == 1:
        await message.answer(t(lang, "proof_got", n=n))


@router.callback_query(F.data == "proof_cancel")
async def proof_cancel(callback: CallbackQuery, lang: str, state: FSMContext):
    sub_id = (await state.get_data()).get("sub_id")
    if sub_id:
        cancel_submission(sub_id, callback.from_user.id)
    await state.clear()
    await callback.answer(t(lang, "cancelled"))


@router.callback_query(F.data == "proof_submit")
async def proof_submit(callback: CallbackQuery, bot, lang: str, state: FSMContext):
    sub_id = (await state.get_data()).get("sub_id")
    if not sub_id:
        await callback.answer(t(lang, "error"), show_alert=True)
        return
    n = submit_submission(sub_id, callback.from_user.id)
    if not n:
        await callback.answer(t(lang, "proof_empty"), show_alert=True)
        return
    await state.clear()
    await callback.answer()
    await callback.message.answer(t(lang, "proof_submitted"))
    await notify_submission(sub_id)


async def notify_submission(sub_id):
    """Отправляет администраторам отчёт со скриншотами и кнопками проверки."""
    from config import ADMIN_IDS
    sub = get_submission(sub_id)
    files = submission_files(sub_id)
    u = get_user(sub["user_id"]) or {}
    head = (f"📋 <b>Отчёт по заданию #{sub['task_id']}</b> · заявка #{sub_id}\n"
            f"«{esc(sub['title'])}» · награда {sub['reward']} NC\n"
            f"👤 {esc(u.get('first_name') or '—')} "
            f"{('@' + esc(u['username'])) if u.get('username') else ''} · ID <code>{sub['user_id']}</code>")
    markup = kb([[("✅ Принять", f"tsub_ok_{sub_id}"), ("❌ Отклонить", f"tsub_no_{sub_id}")]])
    for admin_id in ADMIN_IDS:
        for bot in botpool.all_bots():
            try:
                media = [(InputMediaPhoto if f["file_type"] == "photo" else InputMediaVideo)(
                    media=f["file_id"]) for f in files[:10]]
                if len(media) == 1:
                    m = media[0]
                    if isinstance(m, InputMediaPhoto):
                        await bot.send_photo(admin_id, m.media)
                    else:
                        await bot.send_video(admin_id, m.media)
                else:
                    await bot.send_media_group(admin_id, media)
                await bot.send_message(admin_id, head, reply_markup=markup)
                break
            except Exception as error:
                print(f"[NEXORA] отчёт #{sub_id} → админ {admin_id}: {error}")
