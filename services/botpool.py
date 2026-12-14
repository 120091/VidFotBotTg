"""Пул экземпляров бота (основной + зеркала) и безопасная отправка пользователям."""
import time
from contextvars import ContextVar

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError

from config import ADMIN_IDS
from database.db import conn_ctx, get_user, mark_bot_blocked

POOL = {}            # bot_id -> Bot
CURRENT_BOT = ContextVar("current_bot_id", default=None)   # бот, который обрабатывает апдейт (для ссылок в Pay)
PRIMARY_ID = None
_usernames = {}
_enabled_cache = {"t": 0.0, "data": {}}


def make_bot(token):
    from config import TELEGRAM_PROXY
    kw = {}
    if TELEGRAM_PROXY:
        from aiogram.client.session.aiohttp import AiohttpSession
        kw["session"] = AiohttpSession(proxy=TELEGRAM_PROXY)
    bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML), **kw)
    from services.emoji import EmojiMiddleware
    from services.ui import EditInPlaceMiddleware
    bot.session.middleware(EditInPlaceMiddleware())
    bot.session.middleware(EmojiMiddleware())
    return bot


def register(bot, primary=False):
    global PRIMARY_ID
    POOL[bot.id] = bot
    if primary or PRIMARY_ID is None:
        PRIMARY_ID = bot.id


def primary():
    return POOL.get(PRIMARY_ID)


def all_bots():
    return list(POOL.values())


async def bot_username(bot):
    if bot.id not in _usernames:
        _usernames[bot.id] = (await bot.get_me()).username
    return _usernames[bot.id]


def instance_enabled(bot_id):
    """Включён ли экземпляр в GOD PANEL (кеш 5 секунд)."""
    now = time.monotonic()
    if now - _enabled_cache["t"] > 5:
        try:
            with conn_ctx() as c:
                _enabled_cache["data"] = {
                    r["bot_id"]: bool(r["enabled"])
                    for r in c.execute("SELECT bot_id, enabled FROM bot_instances")}
        except Exception:
            pass
        _enabled_cache["t"] = now
    return _enabled_cache["data"].get(int(bot_id), True)


def _order(user_id):
    u = get_user(user_id) or {}
    first = POOL.get(u.get("last_bot_id"))
    rest = [b for b in POOL.values() if b is not first]
    return ([first] if first else []) + rest


async def notify_user(user_id, text, preferred=None, **kwargs):
    """Пишет пользователю через любой доступный бот пула. True — доставлено."""
    bots = _order(user_id)
    if preferred is not None:
        bots = [preferred] + [b for b in bots if b is not preferred]
    forbidden = 0
    for b in bots:
        try:
            await b.send_message(int(user_id), text, **kwargs)
            return True
        except TelegramForbiddenError:
            forbidden += 1
        except Exception:
            continue
    if bots and forbidden == len(bots):
        mark_bot_blocked(user_id, True)
    return False


async def notify_admins(text, **kwargs):
    sent = 0
    for admin_id in ADMIN_IDS:
        for b in all_bots():
            try:
                await b.send_message(admin_id, text, **kwargs)
                sent += 1
                break
            except Exception:
                continue
    return sent
