"""Современный вид: цветные кнопки Bot API (style), карточка-главная, баннер.
Выключается настройкой `ui_modern` (0) — клавиатуры станут обычными."""
from database.db import get_setting

_GREEN = ("✅", "🟢", "💰", "➕", "🛒", "🎁", "▶️", "⬆️", "📥", "💳", "🔓")
_RED = ("❌", "🗑", "🚫", "⛔", "⏹", "🔴", "✖️", "🛑")
_BLUE = ("💎", "⭐", "🎮", "🔥", "🏆", "👑", "🚀", "🤖", "🌐", "🔄", "🎲", "📊", "⚙️")


def modern():
    try:
        return int(get_setting("ui_modern") or 0) == 1
    except (TypeError, ValueError):
        return False


def style_for(text):
    s = (text or "").lstrip()
    if s.startswith(_GREEN):
        return "success"
    if s.startswith(_RED):
        return "danger"
    if s.startswith(_BLUE):
        return "primary"
    return None


def bar(done, total, width=10):
    """Полоска прогресса ▰▰▰▱▱."""
    total = max(1, total)
    n = max(0, min(width, round(width * done / total)))
    return "▰" * n + "▱" * (width - n)


def home_card(lang, name, coins, streak, vip_on, bonus_line="", role=""):
    """Красивая главная: заголовок, подзаголовок, сворачиваемая цитата, строки-«ценники»."""
    from services.brand import BRAND
    from services.i18n import t
    sub, perks = t(lang, "home_sub"), t(lang, "home_perks")
    lines = [f"✦ <b>{BRAND}</b> ✦", f"<i>{sub}</i>", "",
             f"<blockquote expandable>{perks}</blockquote>", "",
             f"👤 <b>{name}</b>",
             (role if role else f"🪙 {t(lang, 'home_balance')}: <b>{coins} NC</b>"),
             f"🔥 {t(lang, 'home_streak')}: <b>{streak}</b>" + (" · 💎 VIP" if vip_on else "")]
    if bonus_line:
        lines.append(bonus_line)
    return "\n".join(lines)
