"""Версия бота и мягкое автообновление меню: без /start у пользователя."""
VERSION = "6.0"
CHANGELOG = {
    "ru": "🆕 Бот обновлён до v{v}!\n\n• 🔥 серии входа и награды\n• 🎮 10 игр на монеты\n• 🎁 подарки и избранное\n• 🤖 свои боты-зеркала\n\nМеню уже обновлено — ничего нажимать не нужно.",
    "en": "🆕 Bot updated to v{v}!\n\n• 🔥 login streaks\n• 🎮 10 coin games\n• 🎁 gifts & favorites\n• 🤖 your own mirror bots\n\nYour menu is already refreshed — nothing to press.",
}


def text(lang):
    return CHANGELOG.get(lang, CHANGELOG["ru"]).format(v=VERSION)


async def refresh_user(bot, uid, lang, admin=False):
    """Один раз на версию: короткое сообщение с обновлённой клавиатурой."""
    from database.db import conn_ctx as get_conn, get_setting
    from keyboards.user import main_keyboard
    if get_setting("update_notice") == "off":
        return
    with get_conn() as c:
        row = c.execute("SELECT menu_ver FROM users WHERE user_id=?", (uid,)).fetchone()
        if not row or row[0] == VERSION:
            return
        c.execute("UPDATE users SET menu_ver=? WHERE user_id=?", (VERSION, uid))
    await bot.send_message(uid, text(lang), reply_markup=main_keyboard(lang, admin))
