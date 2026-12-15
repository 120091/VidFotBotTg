"""Общие помощники для обработчиков."""
import html
import time

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import ADMIN_IDS
from services import botpool
from services.i18n import t, variants


def esc(value):
    return html.escape("" if value is None else str(value))


def is_admin(user_id):
    return int(user_id) in ADMIN_IDS


def role_badge(user_id):
    """«Вы владелец» / «Вы администратор»: им баланс не нужен — у них всё бесплатно."""
    from config import OWNER_IDS
    uid = int(user_id)
    if uid in OWNER_IDS:
        return "👑 <b>ВЫ ВЛАДЕЛЕЦ</b> · всё бесплатно"
    if is_admin(uid):
        return "🛡 <b>ВЫ АДМИНИСТРАТОР</b> · всё бесплатно"
    return ""


def menu_btn(key):
    """Фильтр: текст сообщения равен кнопке `key` на любом языке."""
    return F.text.in_(variants(key))


def fmt_dt(dt):
    return dt.strftime("%d.%m.%Y %H:%M UTC") if dt else "—"


def fmt_date(dt):
    return dt.strftime("%d.%m.%Y") if dt else "—"


async def ref_link(bot, user_id):
    return f"https://t.me/{await botpool.bot_username(bot)}?start=ref_{user_id}"


async def safe_edit(message, text, reply_markup=None, **kw):
    """edit_text, который не падает на «message is not modified»."""
    try:
        await message.edit_text(text, reply_markup=reply_markup, **kw)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            try:
                await message.answer(text, reply_markup=reply_markup, **kw)
            except Exception:
                pass


from services import theme as _theme


def kb(rows):
    """rows: [[(text, callback_or_url[, style]), ...], ...]; url, если начинается с http.

    Цвет кнопки задаётся ТОЛЬКО явно третьим элементом кортежа ("primary" — синий,
    "success" — зелёный, "danger" — красный). Автоматической «зебры» по эмодзи нет:
    раньше цвет зависел от первого символа и панель выглядела случайной.
    """
    out = []
    for row in rows:
        line = []
        for item in row:
            text, target = item[0], item[1]
            style = item[2] if len(item) > 2 else None
            extra = {"style": style} if (_theme.modern() and style) else {}
            if str(target).startswith(("http://", "https://", "tg://")):
                line.append(InlineKeyboardButton(text=text, url=target, **extra))
            else:
                line.append(InlineKeyboardButton(text=text, callback_data=target, **extra))
        out.append(line)
    return InlineKeyboardMarkup(inline_keyboard=out)


def menu_row(lang):
    return [(t(lang, "btn_menu"), "menu")]


# простая защита от спама нажатиями: не чаще 1 раза в `sec` на ключ
_last = {}


def throttled(key, sec=1.0):
    now = time.monotonic()
    if now - _last.get(key, 0) < sec:
        return True
    _last[key] = now
    if len(_last) > 5000:
        _last.clear()
    return False
