from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from services.features import is_on
from services.i18n import t


def main_keyboard(lang="ru", admin=False):
    """Главное меню. Отключённые в панели разделы скрываются (админам видны всегда)."""
    spec = [("watch", "btn_watch"), ("upload", "btn_upload"), ("tasks", "btn_tasks"),
            ("refs", "btn_refs"), ("tops", "btn_tops"),
            ("games", "btn_games"), ("shop", "btn_shop"), ("profile", "btn_profile"),
            ("support", "btn_support")]
    items = [t(lang, key) for feat, key in spec if admin or is_on(feat)]
    from services import theme
    if theme.modern() and items:       # главная кнопка на всю ширину — крупнее и заметнее
        rows = [items[:1]] + [items[i:i + 2] for i in range(1, len(items), 2)]
    else:
        rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    # Служебный ряд: спрятать панель, чтобы не мешала. Вернуть — кнопкой «☰ Показать меню»
    # в сообщении или командой /menu.
    rows.append([t(lang, "btn_hide_panel")])
    if admin:
        rows.append([t(lang, "btn_admin")])

    def btn(text, first):
        st = "success" if (theme.modern() and first) else None
        return KeyboardButton(text=text, **({"style": st} if st else {}))
    return ReplyKeyboardMarkup(
        keyboard=[[btn(x, i == 0) for x in row] for i, row in enumerate(rows)],
        resize_keyboard=True, is_persistent=True,
        input_field_placeholder=__import__("services.brand", fromlist=["BRAND"]).BRAND + " ✦")
