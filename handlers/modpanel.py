"""Панель модерации прямо в группе: /panel — принять или отклонить всё очередью одной кнопкой."""
import asyncio

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from database.content import count_content, pending_ids
from database.db import get_setting
from handlers.common import kb
from services import moderation

router = Router(name="modpanel")
_running = False
KIND = {"all": "всё", "photo": "фото", "video": "видео"}


def _in_group(chat_id):
    return int(get_setting("mod_chat_id") or 0) == chat_id


def _panel():
    n = {k: len(pending_ids(None if k == "all" else k)) for k in KIND}
    text = (f"🛡 <b>Панель модерации</b>\n\n⏳ В очереди: <b>{n['all']}</b> (📸 {n['photo']} · 🎬 {n['video']})\n"
            f"✅ Принято: {count_content('approved')} · 🙈 Скрыто: {count_content('hidden')}\n\n"
            "<i>Массовые кнопки действуют на всю очередь. Сообщения обновляются по одному — из-за лимитов Telegram.</i>")
    markup = kb([
        [(f"✅ Принять всё ({n['all']})", "mp_approve_all"), (f"❌ Отклонить всё ({n['all']})", "mp_reject_all")],
        [(f"✅ Фото ({n['photo']})", "mp_approve_photo"), (f"✅ Видео ({n['video']})", "mp_approve_video")],
        [(f"❌ Фото ({n['photo']})", "mp_reject_photo"), (f"❌ Видео ({n['video']})", "mp_reject_video")],
        [("🔄 Обновить", "mp_refresh")]])
    return text, markup


@router.message(Command("panel"), F.chat.type.in_({"group", "supergroup"}))
async def panel(message: Message):
    if not _in_group(message.chat.id):
        return
    text, markup = _panel()
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "mp_refresh")
async def refresh(callback: CallbackQuery):
    if not _in_group(callback.message.chat.id):
        return await callback.answer()
    await callback.answer()
    text, markup = _panel()
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass


@router.callback_query(F.data.regexp(r"^mp_(approve|reject)_(all|photo|video)$"))
async def ask(callback: CallbackQuery):
    if not _in_group(callback.message.chat.id):
        return await callback.answer()
    _, action, kind = callback.data.split("_")
    n = len(pending_ids(None if kind == "all" else kind))
    if not n:
        return await callback.answer("В очереди таких нет.", show_alert=True)
    await callback.answer()
    verb = "Принять" if action == "approve" else "Отклонить (и убрать из группы)"
    await callback.message.edit_text(f"{verb}: <b>{KIND[kind]}</b> — {n} шт.?\nКто нажал: {callback.from_user.full_name}",
                                     reply_markup=kb([[("✅ Да", f"mpy_{action}_{kind}"), ("✖️ Отмена", "mp_refresh")]]))


@router.callback_query(F.data.regexp(r"^mpy_(approve|reject)_(all|photo|video)$"))
async def run(callback: CallbackQuery, bot):
    global _running
    if not _in_group(callback.message.chat.id):
        return await callback.answer()
    if _running:
        return await callback.answer("Массовое действие уже идёт.", show_alert=True)
    _, action, kind = callback.data.split("_")
    ids = pending_ids(None if kind == "all" else kind)
    await callback.answer()
    await callback.message.edit_text(f"⏳ Обрабатываю {len(ids)}… ({callback.from_user.full_name})")
    _running = True
    chat_id, name, uid = callback.message.chat.id, callback.from_user.full_name, callback.from_user.id

    async def job():
        global _running
        try:
            async def done(ok, skipped):
                text, markup = _panel()
                await bot.send_message(chat_id, f"✅ Готово ({name}): {'принято' if action == 'approve' else 'отклонено'} "
                                                f"<b>{ok}</b>, пропущено {skipped}.\n\n" + text, reply_markup=markup)
            await moderation.bulk(bot, action, ids, uid, name, report=done)
        finally:
            _running = False
    asyncio.create_task(job())
