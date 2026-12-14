"""Анимированные (кастомные) эмодзи Telegram вместо обычных.

Как это работает
  * На старте бот скачивает наборы из настройки `emoji_sets` (getStickerSet) и запоминает,
    какой custom_emoji_id соответствует какому обычному эмодзи (по полю sticker.emoji).
    Наборы идут по приоритету: если эмодзи есть в первом наборе — берётся он.
  * Все исходящие сообщения автоматически проходят через EmojiMiddleware:
    в тексте обычные эмодзи заменяются на <tg-emoji>, а у кнопок ставится icon_custom_emoji_id.
  * Если Telegram отклонит такое сообщение (например, у владельца бота нет Premium) —
    сообщение тут же уходит повторно с обычными эмодзи. Пользователь ничего не теряет.
Требование Telegram (Bot API 9.4+): у владельца бота должна быть подписка Telegram Premium.
"""
import re
import traceback

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import (
    CopyMessage, EditMessageCaption, EditMessageReplyMarkup, EditMessageText,
    SendMessage, SendPhoto, SendVideo,
)
from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from database.db import conn_ctx, get_setting

MAP = {}          # нормализованный эмодзи -> custom_emoji_id
LOADED = {"sets": {}, "error": ""}

_VS = "️"
# Символы эмодзи (диапазоны). Достаточно для интерфейса бота.
_EMOJI_RE = re.compile(
    "(?:[\U0001F1E6-\U0001F1FF]{2}"
    "|[#*0-9]️?⃣"
    "|(?:[©®‼⁉™ℹ↔-↪⌚-⏿Ⓜ▪-◾"
    "☀-➿⤴⤵⬅-⭕〰〽㊗㊙"
    "\U0001F000-\U0001FAFF])️?(?:‍(?:[☀-➿\U0001F000-\U0001FAFF])️?)*"
    ")")
_TAG_RE = re.compile(r"(<[^>]*>)")


def norm(ch):
    return ch.replace(_VS, "")


def enabled():
    return bool(MAP) and bool(int(get_setting("animated_emoji") or 0))


# ---------- загрузка наборов ----------

def _db_init():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS emoji_cache (
            ch TEXT PRIMARY KEY, custom_id TEXT NOT NULL, set_name TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS emoji_overrides (
            ch TEXT PRIMARY KEY, custom_id TEXT NOT NULL)""")


def load_from_db():
    _db_init()
    MAP.clear()
    with conn_ctx() as c:
        for r in c.execute("SELECT ch, custom_id FROM emoji_cache"):
            MAP[r["ch"]] = r["custom_id"]
        for r in c.execute("SELECT ch, custom_id FROM emoji_overrides"):
            MAP[r["ch"]] = r["custom_id"]
    return len(MAP)


async def refresh(bot):
    """Скачивает наборы и обновляет кэш. Возвращает (кол-во эмодзи, ошибки)."""
    _db_init()
    names = [n.strip() for n in str(get_setting("emoji_sets") or "").replace(";", ",").split(",") if n.strip()]
    found, errors, per_set = {}, [], {}
    for name in names:
        try:
            st = await bot.get_sticker_set(name)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}")
            continue
        per_set[name] = 0
        for s in st.stickers:
            if not s.custom_emoji_id:
                continue
            for ch in _EMOJI_RE.findall(s.emoji or ""):
                key = norm(ch)
                if key and key not in found:
                    found[key] = (s.custom_emoji_id, name)
                    per_set[name] += 1
    if found:
        with conn_ctx() as c:
            c.execute("DELETE FROM emoji_cache")
            c.executemany("INSERT INTO emoji_cache (ch, custom_id, set_name) VALUES (?,?,?) ON CONFLICT(ch) DO UPDATE SET custom_id = excluded.custom_id, set_name = excluded.set_name",
                          [(k, v[0], v[1]) for k, v in found.items()])
    load_from_db()
    LOADED["sets"], LOADED["error"] = per_set, "; ".join(errors)
    return len(MAP), errors


def set_override(ch, custom_id):
    _db_init()
    with conn_ctx() as c:
        if custom_id:
            c.execute("INSERT INTO emoji_overrides (ch, custom_id) VALUES (?,?) ON CONFLICT(ch) DO UPDATE SET custom_id = excluded.custom_id",
                      (norm(ch), custom_id))
        else:
            c.execute("DELETE FROM emoji_overrides WHERE ch = ?", (norm(ch),))
    load_from_db()


# ---------- подстановка ----------

def decorate_html(text):
    """Заменяет обычные эмодзи в HTML-тексте на <tg-emoji>. Теги не трогает."""
    if not text or not MAP:
        return text
    parts = _TAG_RE.split(text)
    inside = 0
    for i, part in enumerate(parts):
        if i % 2:                      # тег
            low = part.lower()
            if low.startswith("<tg-emoji"):
                inside += 1
            elif low.startswith("</tg-emoji"):
                inside = max(0, inside - 1)
            continue
        if inside:
            continue

        def repl(m, _map=MAP):
            cid = _map.get(norm(m.group(0)))
            return f'<tg-emoji emoji-id="{cid}">{m.group(0)}</tg-emoji>' if cid else m.group(0)
        parts[i] = _EMOJI_RE.sub(repl, part)
    return "".join(parts)


def strip_lead_emoji(text):
    """('🔥 Текст') -> ('🔥', 'Текст') если в начале стоит эмодзи с анимированной версией."""
    m = _EMOJI_RE.match(text or "")
    if m and MAP.get(norm(m.group(0))):
        return MAP[norm(m.group(0))], text[m.end():].lstrip()
    return None, text


def decorate_buttons(markup):
    """Кнопкам с эмодзи в начале текста ставит анимированную иконку."""
    if isinstance(markup, InlineKeyboardMarkup):
        rows = markup.inline_keyboard
    elif isinstance(markup, ReplyKeyboardMarkup):
        rows = markup.keyboard
    else:
        return markup
    for row in rows:
        for b in row:
            if isinstance(b, KeyboardButton) and b.icon_custom_emoji_id:
                continue
            if getattr(b, "icon_custom_emoji_id", None):
                continue
            cid, rest = strip_lead_emoji(b.text)
            if cid and rest:
                b.icon_custom_emoji_id = cid
                b.text = rest
    return markup


def _is_html(method):
    pm = getattr(method, "parse_mode", None)
    return not isinstance(pm, str) or pm.lower() == "html"      # Default(...) = HTML


def _decorated(method):
    """Возвращает копию метода с анимированными эмодзи или None, если менять нечего."""
    if not enabled():
        return None
    changed = {}
    if isinstance(method, (SendMessage, EditMessageText)) and not method.entities and _is_html(method):
        new = decorate_html(method.text)
        if new != method.text:
            changed["text"] = new
    if isinstance(method, (SendPhoto, SendVideo, CopyMessage, EditMessageCaption)) \
            and not getattr(method, "caption_entities", None) and _is_html(method):
        cap = getattr(method, "caption", None)
        if cap:
            new = decorate_html(cap)
            if new != cap:
                changed["caption"] = new
    markup = getattr(method, "reply_markup", None)
    if markup is not None and isinstance(method, (SendMessage, EditMessageText, SendPhoto, SendVideo,
                                                  CopyMessage, EditMessageCaption, EditMessageReplyMarkup)):
        copy = markup.model_copy(deep=True)
        decorate_buttons(copy)
        if copy != markup:
            changed["reply_markup"] = copy
    return method.model_copy(update=changed) if changed else None


class EmojiMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        alt = None
        try:
            alt = _decorated(method)
        except Exception:
            traceback.print_exc()
        if alt is None:
            return await make_request(bot, method)
        try:
            return await make_request(bot, alt)
        except TelegramBadRequest as e:
            # Кастомные эмодзи недоступны (нет Premium у владельца и т.п.) — шлём обычный вариант.
            if "message is not modified" in str(e).lower():
                raise
            return await make_request(bot, method)
