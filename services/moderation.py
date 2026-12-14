"""Отправка материалов на модерацию в общую группу (или админам в личку)."""
import asyncio
import html

from aiogram.exceptions import TelegramRetryAfter

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import ADMIN_IDS
from database.content import set_content_refs
from database.db import get_setting, get_user

STATUS_LABEL = {
    "pending": "⏳ Ожидает",
    "approved": "✅ Принято",
    "rejected": "❌ Отклонено",
    "hidden": "🙈 Скрыто",
    "deleted": "🗑 Удалено",
}


def mod_keyboard(content_id, status="pending", dup_of=None):
    cid = int(content_id)
    if dup_of is None and status == "pending":
        try:
            from database.content import get_content
            dup_of = (get_content(cid) or {}).get("dup_of")
        except Exception:
            dup_of = None
    if status == "pending":
        rows = [[InlineKeyboardButton(text="✅ Принять", callback_data=f"approve_{cid}"),
                 InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_{cid}")],
                [InlineKeyboardButton(text="🙈 Скрыть", callback_data=f"hide_{cid}"),
                 InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_{cid}")]]
        if dup_of:
            rows.append([InlineKeyboardButton(text="🔗 Показать похожий", callback_data=f"dupshow_{dup_of}")])
    elif status == "approved":
        rows = [[InlineKeyboardButton(text="🙈 Скрыть", callback_data=f"hide_{cid}"),
                 InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_{cid}")]]
    elif status == "hidden":
        rows = [[InlineKeyboardButton(text="♻️ Вернуть", callback_data=f"restore_{cid}"),
                 InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_{cid}")]]
    elif status == "rejected":
        rows = [[InlineKeyboardButton(text="✅ Всё же принять", callback_data=f"approve_{cid}"),
                 InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_{cid}")]]
    else:
        return None
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mod_caption(item, status="pending", by=None):
    owner = get_user(item.get("owner_id")) if item.get("owner_id") else None
    name = html.escape((owner or {}).get("first_name") or "—")
    uname = f"@{html.escape(owner['username'])}" if owner and owner.get("username") else "без username"
    kind = "фото" if item["file_type"] == "photo" else "видео"
    text = (f"📥 <b>Материал #{item['id']}</b> · {kind}\n"
            f"👤 Автор: {name} ({uname})\n"
            f"🆔 ID автора: <code>{item.get('owner_id')}</code>\n"
            f"📌 Статус: {STATUS_LABEL.get(status, status)}")
    if by:
        text += f" · {html.escape(str(by))}"
    if item.get("dup_note") and status in ("pending", "rejected"):
        text += "\n\n" + item["dup_note"]
    return text


def mod_targets():
    chat = int(get_setting("mod_chat_id") or 0)
    return [chat] if chat else sorted(ADMIN_IDS)


async def _owner_bot(bot_id):
    """Бот, которому принадлежит file_id: из пула или временный по токену зеркала."""
    from services import botpool
    b = botpool.POOL.get(bot_id)
    if b:
        return b, False
    from database import partners
    row = partners.get_bot(bot_id)
    if row and row.get("token"):
        return botpool.make_bot(row["token"]), True
    return None, False


async def ensure_primary_file(item):
    """Материал из зеркала: file_id действует только в том боте, который его получил. Основной бот
    (он состоит в группе) скачивает файл через бота-владельца и перезаливает — дальше всё как у обычного.
    → обновлённый item или None, если перенести нельзя (например, файл >20 МБ)."""
    from aiogram.types import BufferedInputFile
    from services import botpool
    import io
    main = botpool.primary()
    if not main:
        return item
    owner_id = item.get("file_bot_id")
    if owner_id in (None, main.id):
        return item
    src, temp = await _owner_bot(owner_id)
    if not src:
        return None
    try:
        f = await src.get_file(item["file_id"])
        if (f.file_size or 0) > 20 * 1024 * 1024:
            print(f"[NEXORA] #{item['id']} из зеркала {owner_id}: файл больше 20 МБ — перенос невозможен")
            return None
        buf = io.BytesIO()
        await src.download_file(f.file_path, buf)
        up = BufferedInputFile(buf.getvalue(), "v.mp4" if item["file_type"] == "video" else "p.jpg")
        scratch = sorted(ADMIN_IDS)[0] if ADMIN_IDS else None
        target = int(get_setting("mod_chat_id") or 0) or scratch
        # заливаем напрямую в группу как карточку модерации (см. send_to_moderation), здесь — только в личку владельцу бота
        msg = (await main.send_photo(scratch, up, disable_notification=True) if item["file_type"] == "photo"
               else await main.send_video(scratch, up, disable_notification=True))
        new_id = msg.photo[-1].file_id if item["file_type"] == "photo" else msg.video.file_id
        try:
            await msg.delete()
        except Exception:
            pass
    except Exception as error:
        print(f"[NEXORA] перенос #{item['id']} из зеркала: {error}")
        return None
    finally:
        if temp:
            try:
                await src.session.close()
            except Exception:
                pass
    from database.db import conn_ctx
    with conn_ctx() as c:
        c.execute("UPDATE content SET file_id = ?, file_bot_id = ? WHERE id = ?", (new_id, main.id, item["id"]))
    item = dict(item)
    item["file_id"], item["file_bot_id"] = new_id, main.id
    return item


async def send_to_moderation(bot, item):
    """Шлёт один материал на модерацию. Возвращает True, если хоть куда-то ушёл.
    Всегда действует через ОСНОВНОЙ бот (он в группе); материалы зеркал сначала переносятся."""
    from services import botpool
    main = botpool.primary()
    if main:
        bot = main
        moved = await ensure_primary_file(item)
        if moved is None:
            try:
                await botpool.notify_admins(
                    f"⚠️ Материал #{item['id']} пришёл через зеркало, но перенести его не удалось "
                    "(файл больше 20 МБ или зеркало недоступно). Он остаётся в очереди — посмотри в «Контент».")
            except Exception:
                pass
            return False
        item = moved
    cid = item["id"]
    ok = False
    for target in mod_targets():
        msg = None
        for attempt in range(4):      # лимит группы ~20 сообщений в минуту
            try:
                kw = dict(chat_id=target, caption=mod_caption(item),
                          reply_markup=mod_keyboard(cid), protect_content=False)
                if item["file_type"] == "photo":
                    msg = await bot.send_photo(photo=item["file_id"], **kw)
                else:
                    msg = await bot.send_video(video=item["file_id"], **kw)
                break
            except TelegramRetryAfter as error:
                await asyncio.sleep(min(int(error.retry_after) + 1, 60))
            except Exception as error:
                print(f"[NEXORA] Не удалось отправить #{cid} на модерацию в {target}: {error}")
                break
        if msg is None:
            continue
        if not ok:
            ok = True
            is_group = target < 0
            set_content_refs(cid,
                             storage_chat_id=target if is_group else None,
                             storage_message_id=msg.message_id if is_group else None,
                             mod_chat_id=target, mod_message_id=msg.message_id)
    return ok


def _dirty_table():
    from database.db import conn_ctx
    with conn_ctx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS mod_dirty (content_id INTEGER PRIMARY KEY, since TEXT)")


def mark_dirty(cid, flag=True):
    """Запоминает материал, у которого сообщение в группе не совпадает со статусом (плохая сеть)."""
    from database.db import conn_ctx, now_str
    _dirty_table()
    with conn_ctx() as c:
        if flag:
            c.execute("INSERT OR IGNORE INTO mod_dirty (content_id, since) VALUES (?, ?)", (int(cid), now_str()))
        else:
            c.execute("DELETE FROM mod_dirty WHERE content_id = ?", (int(cid),))


async def refresh_message(bot, item, by=None, tries=3):
    """Приводит сообщение модерации в группе к реальному статусу из базы. → True если совпало."""
    chat, mid = item.get("mod_chat_id"), item.get("mod_message_id")
    status = item.get("status")
    if not chat or not mid:
        return True
    if status == "deleted":
        mark_dirty(item["id"], False)
        return True
    for attempt in range(tries):
        try:
            await bot.edit_message_caption(chat_id=chat, message_id=mid,
                                           caption=mod_caption(item, status, by),
                                           reply_markup=mod_keyboard(item["id"], status))
            mark_dirty(item["id"], False)
            return True
        except TelegramRetryAfter as error:
            await asyncio.sleep(min(int(error.retry_after) + 1, 60))
        except Exception as error:
            text = str(error).lower()
            if "not modified" in text:
                mark_dirty(item["id"], False)
                return True
            if "not found" in text or "can't be edited" in text or "message to edit" in text:
                mark_dirty(item["id"], False)     # сообщения нет — чинить нечего
                return True
            await asyncio.sleep(1.5 * (attempt + 1))
    mark_dirty(item["id"])
    return False


async def resync_dirty(bot, limit=40):
    """Фоновая починка сообщений модерации, которые не удалось обновить сразу."""
    from database.content import get_content
    from database.db import conn_ctx
    _dirty_table()
    with conn_ctx() as c:
        ids = [r[0] for r in c.execute("SELECT content_id FROM mod_dirty LIMIT ?", (limit,))]
    fixed = 0
    for cid in ids:
        item = get_content(cid)
        if not item:
            mark_dirty(cid, False)
            continue
        if await refresh_message(bot, item, tries=2):
            fixed += 1
        await asyncio.sleep(3.2)
    return fixed


async def resync_recent(bot, limit=60):
    """Ручная сверка: проверяет сообщения последних материалов модерации."""
    from database.content import list_content
    n = 0
    for it in list_content(limit=limit):
        if it.get("mod_message_id") and it["status"] != "deleted":
            if await refresh_message(bot, it):
                n += 1
            await asyncio.sleep(3.2)
    return n


async def bulk(bot, action, ids, admin_id, admin_name, report=None):
    """Массовая модерация. Сначала мгновенно меняются статусы в базе (истина),
    потом, не торопясь (лимиты Telegram), обновляются сообщения в группе."""
    from config import ADMIN_IDS
    from database.content import get_content, moderate_content
    from database.db import add_admin_log, get_user
    from services import botpool
    from services.i18n import t
    done, skipped = [], 0
    for cid in ids:
        res = moderate_content(cid, action, admin_id)
        if res.get("ok"):
            done.append((cid, res))
        else:
            skipped += 1
    add_admin_log(admin_id, f"bulk:{action}", details=f"{len(done)} ok / {skipped} skip")
    for cid, res in done:
        item = get_content(cid) or {}
        mark_dirty(cid)            # пока не подтвердим правку в группе — считается несинхронным
        try:
            if action == "approve":
                await archive_approved(bot, cid, by=admin_name, quiet=True)
            await refresh_message(bot, item, admin_name)
            if action in ("reject", "delete"):
                await purge_from_group(bot, item)
                mark_dirty(cid, False)
        except Exception as error:
            print(f"[NEXORA] bulk #{cid}: {error}")
        owner = res.get("owner_id")
        if owner and int(owner) not in ADMIN_IDS and int(owner) != admin_id:
            olang = (get_user(owner) or {}).get("lang") or "ru"
            try:
                if action == "approve":
                    await botpool.notify_user(owner, t(olang, "content_approved", id=cid, reward=res.get("reward", 0)))
                elif action == "reject":
                    await botpool.notify_user(owner, t(olang, "content_rejected", id=cid, reason=""))
            except Exception:
                pass
        await asyncio.sleep(3.2 if (item.get("mod_chat_id") or 0) < 0 else 0.1)
    if report:
        await report(len(done), skipped)
    return len(done), skipped


async def archive_approved(bot, cid, by=None, quiet=False):
    """После принятия гарантирует копию материала в группе-хранилище.

    * Если в группе уже есть сообщение с материалом — пишет под ним «принят».
    * Если его нет (отправка на модерацию не удалась, материал пришёл через зеркало и т.п.) —
      бот сам отправляет файл в группу и запоминает ссылку: зеркала смогут его выдавать.
    * Если группа не настроена, админы получают копию в личку (это не хранилище для зеркал).
    """
    from database.content import get_content
    from services import botpool
    item = get_content(cid)
    if not item:
        return False
    if botpool.primary():
        bot = botpool.primary()
        item = await ensure_primary_file(item)
        if item is None:
            return False
    chat = int(get_setting("mod_chat_id") or 0)
    who = f" · {html.escape(str(by))}" if by else ""
    text = (f"✅ <b>Контент #{cid} принят</b>{who}\n"
            f"👤 Автор: <code>{item.get('owner_id')}</code>")
    if chat and item.get("storage_chat_id") == chat and item.get("storage_message_id"):
        if quiet:
            return True
        try:
            await bot.send_message(chat, text, reply_to_message_id=item["storage_message_id"],
                                   allow_sending_without_reply=True)
            return True
        except Exception as error:
            print(f"[NEXORA] не удалось пометить #{cid} принятым в группе: {error}")
    targets = [chat] if chat else sorted(ADMIN_IDS)
    ok = False
    for target in targets:
        for attempt in range(3):
            try:
                kw = dict(chat_id=target, caption=text + "\n💾 Сохранено в хранилище" if chat else text)
                if item["file_type"] == "photo":
                    msg = await bot.send_photo(photo=item["file_id"], **kw)
                else:
                    msg = await bot.send_video(video=item["file_id"], **kw)
                if chat and not ok:
                    set_content_refs(cid, storage_chat_id=chat, storage_message_id=msg.message_id)
                ok = True
                break
            except TelegramRetryAfter as error:
                await asyncio.sleep(min(int(error.retry_after) + 1, 60))
            except Exception as error:
                print(f"[NEXORA] архив #{cid} → {target}: {error}")
                break
    return ok


async def purge_from_group(bot, item):
    """Отклонён/удалён материал → сообщения с ним удаляются из группы (и из архива).
    Для удаления чужих сообщений боту нужны права администратора с правом удаления."""
    done = False
    seen = set()
    for chat_key, msg_key in (("mod_chat_id", "mod_message_id"), ("storage_chat_id", "storage_message_id")):
        chat, mid = item.get(chat_key), item.get(msg_key)
        if not chat or not mid or (chat, mid) in seen:
            continue
        seen.add((chat, mid))
        try:
            await bot.delete_message(chat, mid)
            done = True
        except Exception as error:
            print(f"[NEXORA] не удалось удалить #{item.get('id')} из группы: {error}")
    return done
