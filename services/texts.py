"""Редактор текстов бота: правки из админ-панели хранятся в таблице text_overrides (nexora.db).

Любая строка интерфейса (ключ из STRINGS) на любом из 7 языков может быть заменена.
Правка действует сразу во всех ботах (основной и зеркала работают в одном процессе),
а «Вернуть стандартный» удаляет правку и возвращает строку из кода.
"""
import re

from database.db import conn_ctx, now_str
from services import i18n

_PH = re.compile(r"\{(\w+)\}")
MAX_LEN = 3500          # запас до лимита Telegram (4096 символов)


def ensure():
    with conn_ctx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS text_overrides ("
                  "lang TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
                  "updated_at TEXT, PRIMARY KEY (lang, key))")


def load():
    """Заполняет кэш правок из базы. Вызывается при старте бота."""
    ensure()
    i18n.OVERRIDES.clear()
    with conn_ctx() as c:
        for row in c.execute("SELECT lang, key, value FROM text_overrides"):
            i18n.OVERRIDES[(row[0], row[1])] = row[2]
    return len(i18n.OVERRIDES)


def placeholders(text):
    return set(_PH.findall(text or ""))


def check(lang, key, new_text):
    """(ok, сообщение). Плейсхолдеры в правке должны совпадать со стандартным текстом."""
    if not new_text or not new_text.strip():
        return False, "⚠️ Текст пустой. Отправь текст или /cancel."
    if len(new_text) > MAX_LEN:
        return False, f"⚠️ Слишком длинный текст ({len(new_text)} симв.). Максимум {MAX_LEN}."
    base = i18n.base_text(lang, key) or ""
    need, got = placeholders(base), placeholders(new_text)
    if need != got:
        missing = ", ".join("{" + p + "}" for p in sorted(need - got)) or "нет"
        extra = ", ".join("{" + p + "}" for p in sorted(got - need)) or "нет"
        return False, (f"⚠️ Плейсхолдеры не совпадают со стандартным текстом.\n"
                       f"Нужно добавить: {missing}\nЛишние: {extra}\n"
                       f"Они должны остаться в тексте как есть, например {{balance}}.")
    return True, ""


def set_text(lang, key, value):
    ensure()
    with conn_ctx() as c:
        c.execute("INSERT INTO text_overrides (lang, key, value, updated_at) VALUES (?,?,?,?) ON CONFLICT(lang, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                  (lang, key, value, now_str()))
    i18n.OVERRIDES[(lang, key)] = value


def reset(lang, key):
    ensure()
    with conn_ctx() as c:
        n = c.execute("DELETE FROM text_overrides WHERE lang = ? AND key = ?", (lang, key)).rowcount
    i18n.OVERRIDES.pop((lang, key), None)
    return n


def is_overridden(lang, key):
    return (lang, key) in i18n.OVERRIDES


def current(lang, key):
    """Что сейчас видит пользователь: правка или стандартный текст."""
    return i18n.OVERRIDES.get((lang, key)) or i18n.base_text(lang, key) or ""


def count():
    return len(i18n.OVERRIDES)
