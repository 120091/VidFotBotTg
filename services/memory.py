"""Память NEXORA: снимок библиотеки контента, закреплённый в группе модерации.

В снимок попадают ТОЛЬКО материалы (ссылки на сообщения группы) и несекретные настройки —
без пользователей, балансов и токенов, поэтому его безопасно держать в группе.
Новый бот/новая база, добавленные в группу, читают закреплённый снимок и сразу получают
всю библиотеку без сканирования истории. Полные копии базы уходят только владельцам в личку.
"""
import gzip
import io
import json

from aiogram.types import BufferedInputFile, InputMediaDocument

from database.db import conn_ctx, get_setting, now_str, set_setting, tx

MARK = "NEXORA-MEMORY"
SECRET_WORDS = ("token", "secret", "password", "key", "hmac", "webhook")
COLS = ("file_id", "file_type", "owner_id", "status", "file_unique_id", "file_bot_id",
        "created_at", "approved_at", "storage_chat_id", "storage_message_id",
        "mod_chat_id", "mod_message_id", "reject_reason", "file_size", "width", "height", "duration", "phash")


def fingerprint():
    with conn_ctx() as c:
        r = c.execute("SELECT COUNT(*) n, COALESCE(MAX(id),0) m, "
                      "COALESCE(SUM(LENGTH(status)),0) s FROM content "
                      "WHERE storage_message_id IS NOT NULL").fetchone()
    return f"{r['n']}:{r['m']}:{r['s']}"


def build():
    with conn_ctx() as c:
        rows = c.execute(f"SELECT {','.join(COLS)} FROM content "
                         "WHERE storage_message_id IS NOT NULL "
                         "AND status IN ('approved','pending','hidden')").fetchall()
        sets = c.execute("SELECT key, value FROM admin_settings").fetchall()
    data = {"v": 1, "at": now_str(),
            "content": [[r[k] for k in COLS] for r in rows],
            "settings": {s["key"]: s["value"] for s in sets
                         if not any(w in s["key"].lower() for w in SECRET_WORDS)
                         and s["key"] not in ("memory_msg_id", "memory_fp", "mod_chat_id")}}
    return gzip.compress(json.dumps(data, ensure_ascii=False).encode()), len(rows)


def _caption(n):
    return (f"🧠 {MARK} · материалов: {n} · {now_str()} UTC\n"
            "Память библиотеки. Не удаляй и не откреплай: по ней новый бот мгновенно "
            "подключается к группе без сканирования.")


async def save(bot, chat_id, force=False):
    """Создаёт/обновляет закреплённый снимок. → True если что-то отправлено."""
    fp = fingerprint()
    if not force and fp == get_setting("memory_fp"):
        return False
    blob, n = build()
    f = BufferedInputFile(blob, filename="nexora_memory.json.gz")
    mid = int(get_setting("memory_msg_id") or 0)
    if mid:
        try:
            await bot.edit_message_media(
                InputMediaDocument(media=f, caption=_caption(n)), chat_id=chat_id, message_id=mid)
            set_setting("memory_fp", fp)
            return True
        except Exception as e:
            if "not modified" in str(e).lower():
                set_setting("memory_fp", fp)
                return False
    msg = await bot.send_document(chat_id, f, caption=_caption(n), disable_notification=True)
    set_setting("memory_msg_id", msg.message_id)
    set_setting("memory_fp", fp)
    try:
        await bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
    except Exception:
        pass
    return True


async def restore(bot, chat_id):
    """Читает закреплённый снимок группы. → число добавленных материалов (0 — снимка нет)."""
    try:
        pinned = (await bot.get_chat(chat_id)).pinned_message
    except Exception:
        return 0
    doc = getattr(pinned, "document", None)
    if not doc or MARK not in (pinned.caption or ""):
        return 0
    try:
        buf = io.BytesIO()
        await bot.download(doc, destination=buf)
        data = json.loads(gzip.decompress(buf.getvalue()))
    except Exception:
        return 0
    return apply(data, chat_id, pinned.message_id, await _me(bot))


async def _me(bot):
    try:
        return (await bot.me()).id
    except Exception:
        return None


def apply(data, chat_id, memory_msg_id, bot_id):
    added = 0
    with tx() as conn:
        for row in data.get("content", []):
            d = dict(zip(COLS, row))
            if not d.get("storage_message_id"):
                continue
            if d.get("file_unique_id") and conn.execute(
                    "SELECT 1 FROM content WHERE file_unique_id = ?",
                    (d["file_unique_id"],)).fetchone():
                continue
            d["file_bot_id"] = None; d.setdefault("phash", None)  # file_id чужого бота не годится: доставка — копией из группы
            d["storage_chat_id"] = d["mod_chat_id"] = chat_id
            conn.execute(f"INSERT INTO content ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
                         [d.get(k) for k in COLS])
            added += 1
        for k, v in (data.get("settings") or {}).items():
            conn.execute("INSERT OR IGNORE INTO admin_settings (key, value, updated_at) VALUES (?,?,?)",
                         (k, v, now_str()))
    set_setting("memory_msg_id", memory_msg_id)
    set_setting("memory_fp", fingerprint())
    return added


async def connect_group(bot, chat_id, notify_id=None):
    """Единая точка подключения группы: память → (если пусто) сканирование → снимок."""
    with conn_ctx() as c:
        have = c.execute("SELECT COUNT(*) FROM content WHERE storage_message_id IS NOT NULL").fetchone()[0]
    restored = 0 if have else await restore(bot, chat_id)
    if restored:
        if notify_id:
            try:
                await bot.send_message(notify_id, f"🧠 Память группы прочитана: <b>{restored}</b> материалов "
                                                  "подключено мгновенно. Можно смотреть!")
            except Exception:
                pass
        return "restored"
    if have:
        await save(bot, chat_id)
        return "known"
    # Группа без памяти: сканирование истории убрано по требованию — просто сохраняем память сейчас.
    await save(bot, chat_id, True)
    return "saved"
