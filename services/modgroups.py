"""Группы-архивы: несколько групп, выбор основной, отвязка и полное забывание контента.

Правила простые:
* основная группа (`mod_chat_id`) — туда бот пишет карточки модерации и архив;
* дополнительные (`mod_chats`) — могут присылать материалы, но пишет всегда основная;
* отвязка группы не удаляет файлы в Telegram — бот просто забывает, где они лежали;
* «забыть контент» — мягкое удаление всех материалов, лента становится пустой.
"""
import json

from database.db import get_setting, set_setting


def _clean(chat_id):
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return 0
    return cid if cid < 0 else 0


def extras():
    """Дополнительные группы-архивы (без основной)."""
    raw = str(get_setting("mod_chats") or "").strip()
    out = []
    for part in raw.replace(";", ",").split(","):
        cid = _clean(part)
        if cid and cid not in out:
            out.append(cid)
    return out


def main():
    return _clean(get_setting("mod_chat_id") or 0)


def all_groups():
    """[(chat_id, is_main)] — сначала основная."""
    out = []
    m = main()
    if m:
        out.append((m, True))
    for cid in extras():
        if cid != m:
            out.append((cid, False))
    return out


def ids():
    return [cid for cid, _ in all_groups()]


def in_groups(chat_id):
    try:
        return int(chat_id) in ids()
    except (TypeError, ValueError):
        return False


def _save(extra_ids):
    seen = []
    for cid in extra_ids:
        if cid and cid not in seen and cid != main():
            seen.append(cid)
    set_setting("mod_chats", ",".join(str(c) for c in seen))


def attach(chat_id, *, make_main=True):
    """Привязать группу. Если основной ещё нет — станет основной."""
    cid = _clean(chat_id)
    if not cid:
        return None
    if make_main or not main():
        old = main()
        set_setting("mod_chat_id", cid)
        drop = [c for c in extras() if c != cid and c != old]
        _save(drop)
        return "main"
    if cid != main() and cid not in extras():
        _save(extras() + [cid])
    return "extra"


def set_main(chat_id):
    cid = _clean(chat_id)
    if not cid:
        return False
    old = main()
    rest = [c for c in extras() if c != cid]
    set_setting("mod_chat_id", cid)
    if old and old != cid:
        rest.append(old)
    _save(rest)
    return True


def detach(chat_id):
    """Отвязать группу: бот перестаёт её знать (файлы в Telegram не трогаем)."""
    cid = _clean(chat_id)
    if not cid:
        return False
    if cid == main():
        set_setting("mod_chat_id", 0)
        rest = extras()
        _save(rest)
        return True
    rest = [c for c in extras() if c != cid]
    if len(rest) == len(extras()):
        return False
    _save(rest)
    return True


def detach_all():
    set_setting("mod_chat_id", 0)
    set_setting("mod_chats", "")
    return True


async def check(bot, chat_id):
    """Проверка доступа: ('ok'|'no_rights'|'gone'|'error', подпись)."""
    try:
        chat = await bot.get_chat(int(chat_id))
    except Exception as exc:
        text = str(exc).lower()
        gone = any(k in text for k in ("not found", "chat not found", "kicked", "deactivated"))
        return ("gone" if gone else "error"), str(exc)[:120]
    name = getattr(chat, "title", None) or str(chat_id)
    try:
        me = await bot.me()
        member = await bot.get_chat_member(int(chat_id), me.id)
        if member.status not in ("administrator", "creator"):
            return "no_rights", name
    except Exception:
        return "no_rights", name
    return "ok", name


def forget_links(chat_id=None):
    """Забыть, где лежат материалы: ссылки на сообщения в группе стираются."""
    from database.db import conn_ctx
    with conn_ctx() as c:
        if chat_id is None:
            c.execute("""UPDATE content SET storage_chat_id = NULL, storage_message_id = NULL,
                         mod_chat_id = NULL, mod_message_id = NULL""")
        else:
            c.execute("""UPDATE content SET storage_chat_id = NULL, storage_message_id = NULL,
                         mod_chat_id = NULL, mod_message_id = NULL
                         WHERE storage_chat_id = ? OR mod_chat_id = ?""", (int(chat_id), int(chat_id)))


def forget_content():
    """Мягко удалить все материалы и очистить память: бот начинает с чистого листа."""
    from database.db import conn_ctx, set_setting
    with conn_ctx() as c:
        cur = c.execute("""UPDATE content SET status = 'deleted'
                           WHERE status IN ('pending', 'approved', 'hidden')""")
        affected = cur.rowcount
        c.execute("""UPDATE content SET storage_chat_id = NULL, storage_message_id = NULL,
                     mod_chat_id = NULL, mod_message_id = NULL""")
        try:
            c.execute("DELETE FROM content_reports")
        except Exception:
            pass
    try:
        from database.db import conn_ctx as _cc
        with _cc() as c:
            c.execute("DELETE FROM mod_dirty")
    except Exception:
        pass
    for key in ("memory_msg_id", "memory_fp", "memory_chat_id"):
        try:
            set_setting(key, 0 if key != "memory_fp" else "")
        except Exception:
            pass
    try:
        from database.db import conn_ctx as _cc2
        with _cc2() as c:
            c.execute("DELETE FROM partner_file_cache")
    except Exception:
        pass
    return affected


def stats():
    """Сколько материалов уже принято, сколько ждёт и сколько без ссылки на сообщение."""
    from database.db import conn_ctx
    with conn_ctx() as c:
        pending = c.execute("SELECT COUNT(*) n FROM content WHERE status = 'pending'").fetchone()["n"]
        approved = c.execute("SELECT COUNT(*) n FROM content WHERE status = 'approved'").fetchone()["n"]
        lost = c.execute("""SELECT COUNT(*) n FROM content WHERE status = 'approved'
                            AND (storage_message_id IS NULL OR storage_message_id = 0)""").fetchone()["n"]
        reports = c.execute("SELECT COUNT(*) n FROM content_reports").fetchone()["n"] if _has(c, "content_reports") else 0
    return {"pending": int(pending), "approved": int(approved), "lost": int(lost), "reports": int(reports)}


def _has(conn, table):
    try:
        conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        return True
    except Exception:
        return False


def dump():
    return json.dumps([{"id": cid, "main": m} for cid, m in all_groups()], ensure_ascii=False)
