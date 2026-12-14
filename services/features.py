"""Включение/отключение разделов бота из GOD PANEL."""
from database.db import get_setting

# ключ кнопки меню -> имя функции
MENU_FEATURE = {
    "btn_watch": "watch", "btn_upload": "upload", "btn_tasks": "tasks", "btn_refs": "refs",
    "btn_tops": "tops", "btn_vip": "vip", "btn_buy": "shop", "btn_shop": "shop",
    "btn_donate": "donate", "btn_games": "games", "btn_profile": "profile", "btn_support": "support",
}
_LEGACY = {"watch": "view_enabled", "upload": "upload_enabled", "tasks": "tasks_enabled",
           "reports": "reports_enabled", "streak": "streak_enabled"}

TITLES = {
    "watch": "👀 Смотреть", "upload": "📤 Отправить контент", "tasks": "📋 Задания",
    "refs": "👥 Рефералы", "tops": "🏆 Топы", "vip": "💎 VIP", "shop": "🛍 Магазин",
    "donate": "❤️ Поддержать проект", "profile": "👤 Профиль", "support": "🆘 Поддержка",
    "promo": "🎁 Промокоды", "mirrors": "🪞 Зеркала", "partners": "🤖 Мои боты", "chat": "💬 Просмотр в чатах", "lang": "🌐 Язык", "games": "🎮 Игры на NC",
    "reports": "🚩 Жалобы", "favs": "⭐ Избранное", "streak": "🔥 Серия дней", "badges": "🏅 Значки",
    "transfer": "🎁 Подарки NC друзьям", "notify": "🔔 Выбор рассылок пользователем",
}


def key_of(feature):
    return _LEGACY.get(feature, f"feat_{feature}")


def is_on(feature):
    return bool(int(get_setting(key_of(feature)) or 0))
