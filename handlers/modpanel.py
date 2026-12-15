"""Панель модерации прямо в группе: /panel — принять или отклонить всё очередью одной кнопкой.

Сюда же относится приём материала прямо из группы: фото/видео, отправленное
владельцем или админом в группу-архив, сохраняется автоматически, без кнопок.
"""
import asyncio
import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from config import OWNER_IDS
from database.content import add_group_content, count_content, pending_ids, set_content_refs
from database.db import get_setting
from handlers.common import kb
from services import moderation

router = Router(name="modpanel")
_running = False
KIND = {"all": "всё", "photo": "фото", "video": "видео"}


def _in_group(chat_id):
    from services.modgroups import in_groups
    return in_groups(chat_id)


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


# альбомы: о сохранении сообщаем один раз, чтобы не засыпать группу ответами
_album_notified = {}


def _album_seen(chat_id, group):
    if not group:
        return False
    key = (chat_id, group)
    now = time.time()
    if key in _album_notified:
        return True
    if len(_album_notified) > 300:            # простая уборка старых записей
        for k, ts in list(_album_notified.items()):
            if now - ts > 600:
                _album_notified.pop(k, None)
    _album_notified[key] = now
    return False


async def _save_group_media(message: Message, bot, file_id, unique_id, file_type):
    """Владелец/админ прислал файл в группу-архив → сразу в базу, статус «принято»."""
    user = message.from_user
    if user is None or user.is_bot:
        return
    from handlers.content import is_trusted
    if not await is_trusted(bot, user.id):
        return
    from services import similar
    meta = similar.meta_of(message, file_type)
    meta["phash"] = await similar.preview_hash(bot, message, file_type)
    res = add_group_content(file_id, file_type, user.id, bot.id, unique_id, meta,
                            storage_chat_id=message.chat.id,
                            storage_message_id=message.message_id)
    if _album_seen(message.chat.id, message.media_group_id):
        return
    if res.get("ok"):
        main_group = int(get_setting("mod_chat_id") or 0)
        if main_group and message.chat.id != main_group:
            # Дополнительные группы — вход/зеркало архива; каноническая копия всегда в основной.
            try:
                copied = await bot.copy_message(main_group, message.chat.id, message.message_id)
                set_content_refs(res["id"], storage_chat_id=main_group,
                                 storage_message_id=copied.message_id)
            except Exception as error:
                print(f"[NEXORA] archive copy #{res['id']}: {type(error).__name__}: {error}")
        who = "владелец" if user.id in OWNER_IDS else "администратор"
        nick = f" @{user.username}" if user.username else ""
        await message.reply(f"💾 Сохранено в архив: #{res['id']} · от {who}{nick} · {user.id}")
    elif res.get("error") == "dup":
        await message.reply("♻️ Такой материал уже есть в базе.")


@router.message(F.chat.type.in_({"group", "supergroup"}), F.photo)
async def group_photo(message: Message, bot):
    if not _in_group(message.chat.id):
        return
    p = message.photo[-1]
    await _save_group_media(message, bot, p.file_id, p.file_unique_id, "photo")


@router.message(F.chat.type.in_({"group", "supergroup"}), F.video)
async def group_video(message: Message, bot):
    if not _in_group(message.chat.id):
        return
    v = message.video
    await _save_group_media(message, bot, v.file_id, v.file_unique_id, "video")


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
