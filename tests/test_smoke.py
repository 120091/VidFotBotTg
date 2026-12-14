"""Смоук-тест основного бота и Nexora Pay: прогон реальных апдейтов через
Dispatcher с фейковой сессией Telegram (сеть не используется).

Проверяется, что ключевые хендлеры (start, меню, магазин, профиль, игры, админка,
команды платёжного бота) отрабатывают без исключений, и что ответы уходят в Telegram.

Запуск из папки nexora:
    python tests/test_smoke.py
"""
import asyncio
import os
import shutil
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_smoke")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)

os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["BOT_TOKEN"] = "111111:TESTTOKEN"
os.environ["PAY_BOT_TOKEN"] = "222222:TESTTOKEN"
os.environ["ADMIN_IDS"] = "777"          # наш «админ» в тесте
os.environ["PAY_BOT_USERNAME"] = "PayNexora_bot"
sys.path.insert(0, ROOT)

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.types import (CallbackQuery, Chat, Message, Update, User)

results = {"ok": 0, "fail": 0, "calls": 0}


class FakeSession(BaseSession):
    """Сессия-заглушка: запоминает вызовы и возвращает правдоподобные ответы."""

    def __init__(self):
        super().__init__()

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        results["calls"] += 1
        results.setdefault("methods", []).append(name)
        if name == "GetMe":
            from aiogram.types import User as TgUser
            return TgUser(id=bot.id, is_bot=True, first_name="TestBot", username="test_bot")
        if name in ("SendMessage", "EditMessageText", "SendPhoto", "SendVideo", "SendDocument",
                    "CopyMessage", "SendSticker"):
            return Message(message_id=abs(hash(str(method))) % 10000 + 1, date=datetime.now(),
                           chat=Chat(id=getattr(method, "chat_id", 1), type="private"),
                           text=getattr(method, "text", None) or "x")
        if name in ("AnswerCallbackQuery", "AnswerPreCheckoutQuery", "DeleteMessage",
                    "DeleteWebhook", "SetMyCommands"):
            return True
        if name == "SendInvoice":
            return Message(message_id=99, date=datetime.now(),
                           chat=Chat(id=getattr(method, "chat_id", 1), type="private"), text="invoice")
        if name == "GetStickerSet":
            raise RuntimeError("no sticker set in smoke test")
        if name in ("EditMessageReplyMarkup", "EditMessageCaption"):
            return True
        return True

    async def stream_content(self, *a, **kw):
        yield b""

    async def close(self):
        pass


def make_bot(token):
    bot = Bot(token=token, session=FakeSession(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    return bot


def upd_msg(uid, mid, text=None, chat_type="private", first_name="Tester"):
    u = User(id=uid, is_bot=False, first_name=first_name, username=f"u{uid}")
    msg = Message(message_id=mid, date=datetime.now(), chat=Chat(id=uid, type=chat_type),
                  from_user=u, text=text)
    return Update(update_id=mid, message=msg)


def upd_cb(uid, mid, data, message_id=1):
    u = User(id=uid, is_bot=False, first_name="Tester", username=f"u{uid}")
    msg = Message(message_id=message_id, date=datetime.now(), chat=Chat(id=uid, type="private"),
                  from_user=u, text="x")
    cb = CallbackQuery(id=str(mid), from_user=u, chat_instance="ci", data=data, message=msg)
    return Update(update_id=mid, callback_query=cb)


async def run_case(dp, bot, name, update):
    try:
        await dp.feed_update(bot, update)
        results["ok"] += 1
        print(f"  ✅ {name}")
        return True
    except Exception as e:
        results["fail"] += 1
        print(f"  ❌ {name}: {type(e).__name__}: {e}")
        traceback.print_exc(limit=4)
        return False


async def ensure_user(uid, first_name="Tester"):
    from database.db import create_user
    create_user(uid, f"u{uid}", first_name, "ru", None)


async def main():
    from database.db import init_db
    from database.paydb import init_pay_db
    init_db()
    init_pay_db()

    # ---------- основной бот ----------
    from loader import dp as main_dp
    from handlers import ALL_ROUTERS
    from handlers.middleware import UserContext
    from services.ui import EditSlotMiddleware
    mw = UserContext()
    main_dp.message.outer_middleware(mw)
    main_dp.callback_query.outer_middleware(mw)
    main_dp.callback_query.outer_middleware(EditSlotMiddleware())
    for r in ALL_ROUTERS:
        main_dp.include_router(r)

    main_bot = make_bot("111111:TESTTOKEN")
    admin_bot = make_bot("111111:TESTTOKEN")  # тот же id — как основной

    # Подменяем ботов в пуле на фейковые (без сети): иначе .me() и отправки уйдут в Telegram.
    from services import botpool as _bp
    _bp.POOL.clear()
    _bp.register(main_bot, primary=True)

    USER, ADMIN = 900001, 777
    await ensure_user(USER)
    await ensure_user(ADMIN, "Admin")

    print("\n[1] Основной бот: команды пользователя")
    await run_case(main_dp, main_bot, "/start", upd_msg(USER, 1, "/start"))
    await run_case(main_dp, main_bot, "/menu", upd_msg(USER, 2, "/menu"))
    await run_case(main_dp, main_bot, "/profile", upd_msg(USER, 3, "/profile"))
    await run_case(main_dp, main_bot, "/shop", upd_msg(USER, 4, "/shop"))
    await run_case(main_dp, main_bot, "/tasks", upd_msg(USER, 5, "/tasks"))
    await run_case(main_dp, main_bot, "/refs", upd_msg(USER, 6, "/refs"))
    await run_case(main_dp, main_bot, "/tops", upd_msg(USER, 7, "/tops"))
    await run_case(main_dp, main_bot, "/games", upd_msg(USER, 8, "/games"))
    await run_case(main_dp, main_bot, "/bonus", upd_msg(USER, 9, "/bonus"))
    await run_case(main_dp, main_bot, "/promo", upd_msg(USER, 10, "/promo"))
    await run_case(main_dp, main_bot, "/lang", upd_msg(USER, 11, "/lang"))
    await run_case(main_dp, main_bot, "/support", upd_msg(USER, 12, "/support"))
    await run_case(main_dp, main_bot, "/watch", upd_msg(USER, 13, "/watch"))
    await run_case(main_dp, main_bot, "/upload", upd_msg(USER, 14, "/upload"))
    await run_case(main_dp, main_bot, "/mybots", upd_msg(USER, 15, "/mybots"))
    await run_case(main_dp, main_bot, "/gift", upd_msg(USER, 16, "/gift"))

    print("\n[2] Основной бот: кнопки пользователя")
    for i, data in enumerate(["shop_home", "shop_nc", "g_home", "p_lang", "p_promo",
                              "fav_list", "p_bots", "p_notify"], start=100):
        await run_case(main_dp, main_bot, f"btn {data}", upd_cb(USER, i, data))

    print("\n[3] Основной бот: админка (ID 777)")
    await run_case(main_dp, admin_bot, "/admin", upd_msg(ADMIN, 200, "/admin"))
    for i, data in enumerate(["god_home_0", "god_home_1", "god_home_2", "god_home_3",
                              "god_pay", "god_pl_all_0", "god_users", "god_content"],
                             start=210):
        await run_case(main_dp, admin_bot, f"btn {data}", upd_cb(ADMIN, i, data))

    print("\n[4] Основной бот: постороннему админка недоступна")
    await run_case(main_dp, main_bot, "чужой /admin", upd_msg(USER, 300, "/admin"))
    await run_case(main_dp, main_bot, "чужой god_home", upd_cb(USER, 301, "god_home_0"))

    # ---------- платёжный бот ----------
    print("\n[5] Nexora Pay: команды и кнопки")
    import importlib
    import pay_bot as pb
    from database import pay_apps
    pay_apps.ensure_schema()          # в проде это делает pay_bot.main()
    pay_bot_dp = pb.dp
    pay_bot_inst = make_bot("222222:TESTTOKEN")
    pb.bot = pay_bot_inst
    pb.main_bot = main_bot           # уведомления пользователю — в фейковый бот
    pb.main_bot = main_bot

    await run_case(pay_bot_dp, pay_bot_inst, "/start", upd_msg(USER, 400, "/start"))
    await run_case(pay_bot_dp, pay_bot_inst, "btn m_nc", upd_cb(USER, 401, "m_nc"))
    await run_case(pay_bot_dp, pay_bot_inst, "btn m_vip", upd_cb(USER, 402, "m_vip"))
    await run_case(pay_bot_dp, pay_bot_inst, "btn m_don", upd_cb(USER, 403, "m_don"))
    await run_case(pay_bot_dp, pay_bot_inst, "btn m_hist", upd_cb(USER, 404, "m_hist"))
    await run_case(pay_bot_dp, pay_bot_inst, "/history", upd_msg(USER, 405, "/history"))

    print("\n[6] Nexora Pay: админ-команды (только владельцы)")
    await run_case(pay_bot_dp, pay_bot_inst, "/apps (не админ)", upd_msg(USER, 410, "/apps"))
    await run_case(pay_bot_dp, pay_bot_inst, "/apps (админ)", upd_msg(ADMIN, 411, "/apps"))
    await run_case(pay_bot_dp, pay_bot_inst, "/refund (не админ)", upd_msg(USER, 412, "/refund abc"))

    print(f"\n===== ИТОГО: {results['ok']} ок, {results['fail']} ошибок, "
          f"вызовов к Telegram: {results['calls']} =====")
    from collections import Counter
    c = Counter(results.get("methods", []))
    print("Методы:", dict(c.most_common()))
    return 0 if results["fail"] == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
