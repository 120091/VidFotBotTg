"""Восстановление контента из группы, синхронизация админов группы, копия базы в группу."""
import html

from aiogram import F
from aiogram.types import CallbackQuery, ChatMemberUpdated

from config import ADMIN_IDS, OWNER_IDS
from database.db import add_extra_admin, get_setting, set_setting
from handlers.admin.base import audit, new_router
from handlers.common import kb

router = new_router()


@router.my_chat_member()
async def bot_added(event: ChatMemberUpdated, bot):
    """Бота добавили в группу: если это сделал админ — группа становится базой контента сама,
    без команд. Бот тут же начинает работать с её материалами."""
    chat = event.chat
    if chat.type not in ("group", "supergroup"):
        return
    from database import partners as _P
    if _P.get_bot(bot.id):                      # это зеркало, а не основной бот
        if chat.id == int(get_setting("mod_chat_id") or 0):
            _P.set_in_group(bot.id, event.new_chat_member.status in ("member", "administrator"))
        return
    if event.new_chat_member.status not in ("member", "administrator"):
        return
    if event.from_user.id not in ADMIN_IDS:
        return
    current = int(get_setting("mod_chat_id") or 0)
    if current and current != chat.id:
        try:
            await bot.send_message(event.from_user.id,
                                   "ℹ️ Эта группа не стала центром модерации — уже задана другая. "
                                   "Чтобы сменить: GOD PANEL → Настройки → Группа модерации.")
        except Exception:
            pass
        return
    set_setting("mod_chat_id", chat.id)
    try:
        await bot.send_message(chat.id, "✅ NEXORA подключён: эта группа — архив и модерация. "
                                        "Для удаления отклонённого и работы с кнопками выдай мне права администратора.")
    except Exception:
        pass
    from services import memory
    await memory.connect_group(bot, chat.id, event.from_user.id)


@router.callback_query(F.data == "god_syncadmins")
async def cb_sync(callback: CallbackQuery, bot):
    """Показывает админов группы; владелец сам решает, кого сделать админом бота."""
    await callback.answer()
    group = int(get_setting("mod_chat_id") or 0)
    if callback.from_user.id not in OWNER_IDS:
        await callback.message.answer("⛔ Только владелец.")
        return
    if not group:
        await callback.message.answer("Группа модерации не задана.")
        return
    from config import ADMIN_IDS
    try:
        members = await bot.get_chat_administrators(group)
    except Exception as error:
        await callback.message.answer(f"Не удалось получить список: {html.escape(str(error))}")
        return
    rows, lines = [], []
    for m in members:
        u = m.user
        if u.is_bot:
            continue
        known = u.id in ADMIN_IDS
        lines.append(f"{'✅' if known else '➕'} {html.escape(u.full_name)} · <code>{u.id}</code>"
                     f"{' · создатель' if m.status == 'creator' else ''}")
        if not known:
            rows.append([(f"Сделать админом бота: {u.full_name[:20]}", f"god_syncadd_{u.id}")])
    await callback.message.answer(
        "👥 <b>Администраторы группы</b>\n\n" + "\n".join(lines) +
        "\n\nПрава выдаются только по твоему нажатию — автоматически бот их не раздаёт.",
        reply_markup=kb(rows + [[("🏠 Панель", "god_home")]]))


@router.callback_query(F.data.regexp(r"^god_syncadd_\d+$"))
async def cb_syncadd(callback: CallbackQuery):
    if callback.from_user.id not in OWNER_IDS:
        await callback.answer("⛔", show_alert=True)
        return
    uid = int(callback.data.rsplit("_", 1)[1])
    add_extra_admin(uid, callback.from_user.id)
    audit(callback, "admin_add", target=str(uid), details="из группы")
    await callback.answer("Готово")
    await callback.message.answer(f"✅ <code>{uid}</code> теперь админ бота.")
