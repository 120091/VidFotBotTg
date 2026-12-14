"""Запуск партнёрских ботов в одном процессе: у каждого свой long-polling поверх общего Dispatcher."""
import asyncio

import time

from aiogram.exceptions import TelegramConflictError, TelegramUnauthorizedError

from database import partners
from services import botpool

TASKS = {}     # bot_id -> asyncio.Task


async def _decorate(bot):
    """Оформляет зеркало как копию основного: имя, описание, меню команд. Что Telegram не разрешит — пропускаем."""
    try:
        main = botpool.primary()
        mm = await main.get_me() if main else None
        if mm:
            desc = getattr(await main.get_my_description(), 'description', None)
            short = getattr(await main.get_my_short_description(), 'short_description', None)
            if desc:
                await bot.set_my_description(desc)
            if short:
                await bot.set_my_short_description(short)
        from services import commands
        await commands.setup(bot, admins=False)
    except Exception as e:
        print(f"[NEXORA] оформление зеркала {bot.id}: {type(e).__name__}")


async def _poll(dp, bot):
    offset = None
    last_beat = 0.0
    try:
        me = await bot.get_me()
        try:
            await bot.delete_webhook(drop_pending_updates=False)   # иначе getUpdates упрётся в старый вебхук (409)
        except Exception:
            pass
        botpool.register(bot)
        print(f"[NEXORA] партнёрский бот @{me.username} запущен")
        await _decorate(bot)
        while True:
            try:
                updates = await bot.get_updates(offset=offset, timeout=25,
                                                allowed_updates=dp.resolve_used_update_types())
                if time.monotonic() - last_beat > 60:
                    partners.heartbeat(bot.id)
                    last_beat = time.monotonic()
                for up in updates:
                    offset = up.update_id + 1
                    try:
                        await dp.feed_update(bot, up)
                    except Exception as e:
                        print(f"[NEXORA] партнёр {bot.id}: {type(e).__name__}: {e}")
            except TelegramUnauthorizedError:
                partners.set_status(bot.id, "error", "токен отклонён (бот удалён или токен сброшен)")
                row = partners.get_bot(bot.id) or {}
                await botpool.notify_user(row.get("owner_id"), f"⚠️ Зеркало @{row.get('username')} отключено: Telegram отклонил токен. "
                                                               "Если ты сбросил токен в BotFather — создай зеркало заново.")
                await botpool.notify_admins(f"⚠️ Зеркало @{row.get('username')} (владелец {row.get('owner_id')}) отключилось: токен отклонён.")
                break
            except TelegramConflictError:
                partners.set_status(bot.id, "active", "конфликт: тот же токен запущен в другом месте")
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5)
    finally:
        botpool.POOL.pop(bot.id, None)
        try:
            await bot.session.close()
        except Exception:
            pass


_last_group_check = 0.0


async def _check_group(active):
    """Сверяет, в группе ли модерации каждое зеркало (членство проверяет основной бот)."""
    global _last_group_check
    from database.db import get_setting
    if time.monotonic() - _last_group_check < 300:
        return
    _last_group_check = time.monotonic()
    chat = int(get_setting("mod_chat_id") or 0)
    main = botpool.primary()
    if not chat or not main:
        return
    for bid, row in active.items():
        try:
            m = await main.get_chat_member(chat, bid)
            partners.set_in_group(bid, m.status in ("member", "administrator"))
        except Exception:
            partners.set_in_group(bid, False)


async def _pending_check(pending):
    """Зеркало ждёт группу: как только бот добавлен в группу модерации — подключаем."""
    from database.db import get_setting
    chat = int(get_setting("mod_chat_id") or 0)
    main = botpool.primary()
    if not chat or not main:
        return
    for bid in pending:
        try:
            m = await main.get_chat_member(chat, bid)
        except Exception:
            continue
        if m.status in ("member", "administrator"):
            await activate(bid, auto=True)


async def activate(bid, auto=False):
    """Подключает зеркало: снимает «Загрузка контента», шлёт выбор языка тем, кто нажал старт."""
    from aiogram.exceptions import TelegramBadRequest
    from database.db import create_user
    from handlers.start import lang_keyboard
    from services.i18n import t
    if not partners.activate(bid):
        return False
    row = partners.get_bot(bid) or {}
    bot = botpool.POOL.get(int(bid))
    for g in partners.greeted(bid):
        uid = g["user_id"]
        if bot is None:
            continue
        if g.get("message_id"):
            try:
                await bot.delete_message(uid, g["message_id"])
            except (TelegramBadRequest, Exception):
                pass
        try:
            create_user(uid, None, None, "ru", bid)
            await bot.send_message(uid, t("ru", "choose_lang"), reply_markup=lang_keyboard("setlang_"))
        except Exception as e:
            print(f"[NEXORA] зеркало {bid}: приветствие {uid}: {type(e).__name__}")
    partners.clear_greeted(bid)
    await botpool.notify_user(
        row.get("owner_id"),
        f"✅ Зеркало @{row.get('username')} подключено к группе и работает."
        + ("" if auto else " (подключено вручную)"))
    return True


async def sync(dp):
    """Запускает новые активные боты и останавливает выключенные/удалённые."""
    from database.db import get_setting
    on = int(get_setting("feat_partners") or 0)
    rows = partners.list_bots() if on else []
    active = {b["bot_id"]: b for b in rows if b["status"] in ("active", "pending")}
    pending = [b["bot_id"] for b in rows if b["status"] == "pending"]
    for bid in list(TASKS):
        if bid not in active or TASKS[bid].done():
            TASKS.pop(bid).cancel()
            botpool.POOL.pop(bid, None)
    if pending:
        await _pending_check(pending)
    await _check_group({k: v for k, v in active.items() if v["status"] == "active"})
    for bid, row in active.items():
        if bid not in TASKS:
            bot = botpool.make_bot(row["token"])
            TASKS[bid] = asyncio.create_task(_poll(dp, bot))


async def run(dp):
    while True:
        try:
            await sync(dp)
        except asyncio.CancelledError:
            for t in TASKS.values():
                t.cancel()
            raise
        except Exception as e:
            print(f"[NEXORA] partner sync: {e}")
        await asyncio.sleep(20)
