"""Стикеры-реакции. file_id стикера задаётся в GOD PANEL (раздел «Стикеры»)."""
from database.db import get_setting

SLOTS = {
    "welcome": ("sticker_welcome", "Приветствие (первый /start)"),
    "reward": ("sticker_reward", "Награда / задание выполнено"),
    "purchase": ("sticker_purchase", "Успешная покупка NC"),
    "vip": ("sticker_vip", "Получение VIP"),
}


async def send_sticker(bot, chat_id, slot):
    """Тихо отправляет стикер слота, если он настроен. Ошибки игнорируются."""
    key = SLOTS[slot][0]
    file_id = get_setting(key)
    if not file_id:
        return False
    try:
        await bot.send_sticker(chat_id, file_id)
        return True
    except Exception:
        return False
