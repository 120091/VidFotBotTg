"""⭐ Избранное: сохранить материал и вернуться к нему позже."""
from aiogram import F, Router
from aiogram.types import CallbackQuery

from database import favs
from database.content import get_content
from database.db import get_setting
from handlers.common import kb
from handlers.content import deliver, viewer_rows

router = Router(name="favs")


def _t(lang, ru, en):
    return en if lang == "en" else ru


@router.callback_query(F.data.regexp(r"^fav_\d+$"))
async def fav_toggle(callback: CallbackQuery, lang: str):
    cid = int(callback.data[4:])
    res = favs.toggle(callback.from_user.id, cid)
    if res is None:
        return await callback.answer(_t(lang, "Лимит избранного — 100. Убери что-нибудь.", "Favorites limit is 100."), show_alert=True)
    await callback.answer(_t(lang, "⭐ Добавлено в избранное" if res else "Убрано из избранного",
                             "⭐ Saved" if res else "Removed"))
    item = get_content(cid)
    if item:
        try:
            await callback.message.edit_reply_markup(reply_markup=kb(viewer_rows(item, callback.from_user.id, lang)))
        except Exception:
            pass


@router.callback_query(F.data.regexp(r"^favs_\d+$"))
async def fav_view(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    total = favs.count(uid)
    await callback.answer()
    if not total:
        return await callback.message.answer(_t(
            lang, "⭐ В избранном пока пусто. Нажми «☆ Сохранить» под материалом.",
            "⭐ Nothing saved yet. Tap “☆ Save” under any item."))
    i = max(0, min(int(callback.data[5:]), total - 1))
    item = favs.page(uid, i)
    if not item:
        return
    nav = []
    if i > 0:
        nav.append(("◀️", f"favs_{i - 1}"))
    nav.append((f"{i + 1}/{total}", f"favs_{i}"))
    if i < total - 1:
        nav.append(("▶️", f"favs_{i + 1}"))
    rows = [nav, [(_t(lang, "🗑 Убрать", "🗑 Remove"), f"favrm_{item['id']}_{i}")]]
    try:
        await deliver(bot, callback.message.chat.id, item, _t(lang, "⭐ Избранное", "⭐ Favorites"),
                      kb(rows), protect=True)
    except Exception:
        await callback.message.answer(_t(lang, "Не получилось отправить — материал недоступен.",
                                         "Could not send this item."))


@router.callback_query(F.data.regexp(r"^favrm_\d+_\d+$"))
async def fav_remove(callback: CallbackQuery, lang: str):
    _, cid, i = callback.data.split("_")
    favs.toggle(callback.from_user.id, int(cid)) if favs.has(callback.from_user.id, int(cid)) else None
    await callback.answer(_t(lang, "Убрано", "Removed"))
    try:
        await callback.message.delete()
    except Exception:
        pass
