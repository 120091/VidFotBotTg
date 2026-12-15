"""Версия бота и мягкое автообновление меню: без /start у пользователя."""
VERSION = "6.2"
CHANGELOG = {
    "ru": ("🆕 Бот обновлён до v{v}!\n\n"
           "• 💎 оплата криптой (USDT) прямо в боте: монеты, VIP, поддержка\n"
           "• ✏️ своя сумма пополнения — вводишь сколько NC нужно\n"
           "• 💎 VIP: неделя, 3, 6, 12 месяцев и навсегда\n"
           "• 🛍 магазин стал компактным: один тариф — одна кнопка\n"
           "• ☰ панель внизу убирается и возвращается через «Меню» у поля ввода\n"
           "• 🎲 кубики в играх больше не засоряют чат\n\n"
           "Меню уже обновлено — ничего нажимать не нужно."),
    "en": ("🆕 Bot updated to v{v}!\n\n"
           "• 💎 USDT payments inside the bot: coins, VIP, support\n"
           "• ✏️ pick your own top-up amount\n"
           "• 💎 VIP: 1 week, 3, 6, 12 months and lifetime\n"
           "• 🛍 compact shop: one button per plan\n"
           "• ☰ hide and restore the bottom panel via “Menu” near the input field\n"
           "• 🎲 game dice no longer clutter the chat\n\n"
           "Your menu is already refreshed — nothing to press."),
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
