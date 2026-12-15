"""Меню команд (кнопка рядом со скрепкой): разные наборы для пользователей, админов и группы модерации."""
from aiogram.types import (BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat,
                           BotCommandScopeDefault, MenuButtonCommands)

from database.db import SUPPORTED_LANGS, get_setting
from services.i18n import t

USER = ["start", "menu", "watch", "upload", "profile", "shop", "refs", "tops",
        "tasks", "games", "promo", "mybots", "lang", "support", "cancel"]
ADMIN_EXTRA = ["admin", "emoji"]
GROUP = ["queue", "stats", "help"]


def _cmds(lang, names):
    return [BotCommand(command=n, description=t(lang, f"cmd_{n}")[:256]) for n in names]


async def setup(bot, admins=True):
    """Общие команды на всех языках + набор для группы модерации + кнопка меню."""
    for lang in SUPPORTED_LANGS:
        code = None if lang == "en" else lang      # английский — набор по умолчанию
        kw = {"language_code": code} if code else {}
        await bot.set_my_commands(_cmds(lang, USER), scope=BotCommandScopeAllPrivateChats(), **kw)
    await bot.set_my_commands(_cmds("en", USER), scope=BotCommandScopeAllPrivateChats())
    await bot.set_my_commands(_cmds("en", USER), scope=BotCommandScopeDefault())
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    if not admins:
        return
    groups = [int(get_setting("mod_chat_id") or 0)]
    try:
        from services.modgroups import extras
        groups.extend(extras())
    except Exception:
        pass
    for group in set(groups):
        if group < 0:
            try:
                await bot.set_my_commands(_cmds("ru", GROUP), scope=BotCommandScopeChat(chat_id=group))
            except Exception as e:
                print(f"[NEXORA] команды группы: {e}")
    from config import ADMIN_IDS
    for uid in list(ADMIN_IDS):
        await for_user(bot, uid, "ru")


async def for_user(bot, uid, lang, admin=None):
    """Личный набор: язык пользователя + админские команды для админов."""
    from config import ADMIN_IDS
    admin = (uid in ADMIN_IDS) if admin is None else admin
    names = USER + (ADMIN_EXTRA if admin else [])
    try:
        await bot.set_my_commands(_cmds(lang, names), scope=BotCommandScopeChat(chat_id=int(uid)))
    except Exception:
        pass     # пользователь ещё не писал боту — набор появится после /start
