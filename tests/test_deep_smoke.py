"""Расширенный смоук: обход многих экранов GOD PANEL и пользовательских кнопок.
Ловит рантайм-ошибки хендлеров на свежей базе.

Запуск из папки nexora:
    python tests/test_deep_smoke.py
"""
import asyncio
import os
import shutil
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_deep")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)

os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["BOT_TOKEN"] = "111111:TESTTOKEN"
os.environ["PAY_BOT_TOKEN"] = "222222:TESTTOKEN"
os.environ["ADMIN_IDS"] = "777"
os.environ["PAY_BOT_USERNAME"] = "PayNexora_bot"
sys.path.insert(0, ROOT)

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.types import CallbackQuery, Chat, Message, Update, User


class FakeSession(BaseSession):
    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "GetMe":
            return User(id=bot.id, is_bot=True, first_name="TestBot", username="test_bot")
        if name in ("SendMessage", "EditMessageText", "SendPhoto", "SendVideo", "SendDocument"):
            return Message(message_id=1, date=datetime.now(),
                           chat=Chat(id=getattr(method, "chat_id", 1), type="private"),
                           text="x")
        return True

    async def stream_content(self, *a, **kw):
        yield b""

    async def close(self):
        pass


def upd_cb(uid, mid, data):
    u = User(id=uid, is_bot=False, first_name="Tester", username=f"u{uid}")
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=uid, type="private"),
                  from_user=u, text="x")
    cb = CallbackQuery(id=str(mid), from_user=u, chat_instance="ci", data=data, message=msg)
    return Update(update_id=mid, callback_query=cb)


async def main():
    from database.db import init_db
    from database.paydb import init_pay_db
    init_db()
    init_pay_db()
    from database import pay_apps
    pay_apps.ensure_schema()

    from loader import dp
    from handlers import ALL_ROUTERS
    from handlers.middleware import UserContext
    from services.ui import EditSlotMiddleware
    mw = UserContext()
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    dp.callback_query.outer_middleware(EditSlotMiddleware())
    for r in ALL_ROUTERS:
        dp.include_router(r)

    bot = Bot(token="111111:TESTTOKEN", session=FakeSession(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    from services import botpool
    botpool.POOL.clear()
    botpool.register(bot, primary=True)

    from database.db import create_user
    create_user(900001, "u900001", "Tester", "ru", None)
    create_user(777, "admin", "Admin", "ru", None)
    create_user(900002, "u2", "Stranger", "ru", None)

    ADMIN, USER = 777, 900001

    admin_screens = [
        "god_home_0", "god_home_1", "god_home_2", "god_home_3",
        "god_users", "god_content", "god_pay", "god_pl_all_0", "god_pl_fulfilled_0",
        "god_tasks", "god_tickets", "god_cfg_economy", "god_cfg_vip", "god_cfg_xp",
        "god_cfg_referrals", "god_cfg_streak", "god_cfg_gifts", "god_events", "god_promos",
        "god_goals", "god_games", "god_bc", "god_ap", "god_mirrors", "god_pbots",
        "god_emoji", "god_dn", "god_dn_rate", "god_dnv_1", "god_mods_7", "god_sys", "god_feat", "god_log_0", "god_health",
        "god_an_7", "god_an_30", "god_exp",
        "god_tx", "god_txl_ru_0", "god_txl_ja_3", "god_txk_ru_no_funds", "god_txe_ru_no_funds",
        "god_txr_ru_no_funds", "god_txk_de_profile", "god_txl_tr_99",
    ]
    print("[A] Экраны GOD PANEL")
    ok = fail = 0
    mid = 1000
    for d in admin_screens:
        mid += 1
        try:
            await dp.feed_update(bot, upd_cb(ADMIN, mid, d))
            ok += 1
        except Exception as e:
            fail += 1
            print(f"  ❌ {d}: {type(e).__name__}: {str(e)[:200]}")

    user_screens = [
        "shop_home", "shop_nc", "g_home", "g_dice", "g_darts", "g_hoops", "g_goal",
        "g_bowling", "g_duel", "g_slots", "g_coin", "g_cards", "g_mines",
        "p_lang", "p_promo", "fav_list", "p_bots", "p_notify", "p_gift", "p_mirrors",
        "setlang_en", "setlang_ru", "vip_stats", "tops_authors", "tops_viewers",
        "t_list", "r_home",
    ]
    print("[B] Пользовательские экраны")
    for d in user_screens:
        mid += 1
        try:
            await dp.feed_update(bot, upd_cb(USER, mid, d))
            ok += 1
        except Exception as e:
            fail += 1
            print(f"  ❌ {d}: {type(e).__name__}: {str(e)[:200]}")

    print(f"\n===== Экранов пройдено: {ok}, ошибок: {fail} =====")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
