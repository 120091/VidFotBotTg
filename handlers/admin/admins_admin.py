"""Назначение админов — только владельцы (ID из .env / config.py)."""
from aiogram import F
from aiogram.filters import Command
from aiogram.types import Message

from config import OWNER_IDS
from database.db import add_extra_admin, find_user, get_user, list_extra_admins, remove_extra_admin
from handlers.admin.base import audit, new_router
from handlers.common import esc

router = new_router()
OWNER = F.from_user.id.in_(OWNER_IDS)


def _target(arg):
    arg = (arg or "").strip()
    if arg.lstrip("-").isdigit():
        return int(arg)
    u = find_user(arg.lstrip("@")) if arg else None
    return u["user_id"] if u else None


@router.message(Command("admins"), OWNER)
async def admins_list(message: Message):
    lines = [f"👑 <code>{i}</code> (владелец)" for i in sorted(OWNER_IDS)]
    for a in list_extra_admins():
        u = get_user(a["user_id"]) or {}
        lines.append(f"🛡 <code>{a['user_id']}</code> {esc(u.get('first_name') or '')}"
                     f"{(' @' + esc(u['username'])) if u.get('username') else ''}")
    await message.answer(
        "<b>Админы</b>\n\n" + "\n".join(lines) +
        "\n\n<code>/addadmin ID</code> — назначить (можно @username, если он уже есть в боте)\n"
        "<code>/removeadmin ID</code> — снять")


@router.message(Command("addadmin"), OWNER)
async def add_admin(message: Message):
    uid = _target((message.text or "").partition(" ")[2])
    if not uid:
        await message.answer("Укажи ID: <code>/addadmin 123456789</code>")
        return
    if not get_user(uid):
        await message.answer("⚠️ Этот человек ещё не запускал бота. Пусть нажмёт /start, потом повтори.")
        return
    add_extra_admin(uid, message.from_user.id)
    audit(message, "admin_add", f"user:{uid}")
    await message.answer(f"✅ <code>{uid}</code> теперь админ. Ему доступна /admin и модерация.")


@router.message(Command("removeadmin"), OWNER)
async def remove_admin(message: Message):
    uid = _target((message.text or "").partition(" ")[2])
    if not uid:
        await message.answer("Укажи ID: <code>/removeadmin 123456789</code>")
        return
    if remove_extra_admin(uid):
        audit(message, "admin_remove", f"user:{uid}")
        await message.answer(f"✅ <code>{uid}</code> больше не админ.")
    else:
        await message.answer("Владельца снять нельзя.")
