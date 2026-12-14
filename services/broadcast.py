"""Массовая рассылка с ограничением скорости и подробным отчётом."""
import asyncio

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.db import get_setting, mark_bot_blocked, now_str
from database.social import broadcast_audience, update_broadcast
from database.db import get_user
from services import botpool

STOP = set()


def button_markup(text, url):
    if not text or not url:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, url=url)]])


def report_text(b, running=False):
    head = "📨 Рассылка идёт…" if running else (
        "🛑 Рассылка остановлена" if b["status"] == "stopped" else "✅ Рассылка завершена")
    return (f"{head}\n\n👥 Всего адресатов: {b['total']}\n"
            f"✅ Получили: {b['sent']}\n"
            f"🚫 Заблокировали бота: {b['blocked']}\n"
            f"⚠️ Ошибок отправки: {b['failed']}")


async def run_broadcast(bid, src_chat_id, src_message_id, text_payload=None,
                        button=None, progress_cb=None):
    """Рассылает сообщение всем доступным пользователям.

    * Текст уходит через бота, которым пользователь пользовался последним;
    * фото/видео — копированием сообщения админа через основной бот.
    """
    audience = broadcast_audience()
    markup = button_markup(*(button or (None, None)))
    rate = max(1, min(25, int(get_setting("broadcast_rate"))))
    delay = 1.0 / rate
    sent = failed = blocked = 0
    primary = botpool.primary()

    async def flush(final=False, status="running"):
        update_broadcast(bid, sent=sent, failed=failed, blocked=blocked,
                         **({"status": status, "finished_at": now_str()} if final else {}))
        if progress_cb:
            try:
                await progress_cb({"total": len(audience), "sent": sent, "failed": failed,
                                   "blocked": blocked, "status": status}, final)
            except Exception:
                pass

    status = "done"
    for i, uid in enumerate(audience, 1):
        if bid in STOP:
            status = "stopped"
            break
        user = get_user(uid) or {}
        bot = botpool.POOL.get(user.get("last_bot_id")) or primary
        for attempt in range(3):
            try:
                if text_payload:
                    await bot.send_message(uid, text_payload[0], entities=text_payload[1],
                                           parse_mode=None, reply_markup=markup,
                                           disable_web_page_preview=True)
                else:
                    await primary.copy_message(uid, src_chat_id, src_message_id,
                                               reply_markup=markup)
                sent += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except TelegramForbiddenError:
                blocked += 1
                mark_bot_blocked(uid, True)
                break
            except TelegramBadRequest as e:
                failed += 1
                if "chat not found" in str(e).lower():
                    mark_bot_blocked(uid, True)
                break
            except Exception:
                failed += 1
                break
        else:
            failed += 1
        if i % 25 == 0:
            await flush()
        await asyncio.sleep(delay)

    STOP.discard(bid)
    await flush(final=True, status=status)
    return {"total": len(audience), "sent": sent, "failed": failed, "blocked": blocked,
            "status": status}
