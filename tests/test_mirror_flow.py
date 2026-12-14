"""Поток подключения зеркала: pending → «Загрузка контента» один раз → группа → active.

Запуск из папки nexora:
    python tests/test_mirror_flow.py
"""
import asyncio
import os
import shutil
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_mirror")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)
os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["BOT_TOKEN"] = "111111:TESTTOKEN"
os.environ["PAY_BOT_TOKEN"] = "222222:TESTTOKEN"
os.environ["ADMIN_IDS"] = "777"
sys.path.insert(0, ROOT)

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.types import CallbackQuery, Chat, ChatMemberMember, Message, Update, User

PASS = FAIL = 0
SENT = []          # (bot_id, chat_id, text) — что ушло «в Telegram»
DELETED = []       # (bot_id, chat_id, message_id)
GROUP_MEMBERS = set()


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {detail}")


class FakeSession(BaseSession):
    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "GetMe":
            return User(id=bot.id, is_bot=True, first_name="T", username=f"bot{bot.id}")
        if name == "GetChatMember":
            if method.user_id in GROUP_MEMBERS:
                return ChatMemberMember(user=User(id=method.user_id, is_bot=True, first_name="T"),
                                        status="member")
            from aiogram.types import ChatMemberLeft
            return ChatMemberLeft(user=User(id=method.user_id, is_bot=True, first_name="T"))
        if name == "SendMessage":
            SENT.append((bot.id, method.chat_id, method.text))
            return Message(message_id=len(SENT) + 1000, date=datetime.now(),
                           chat=Chat(id=method.chat_id, type="private"), text=method.text)
        if name == "DeleteMessage":
            DELETED.append((bot.id, method.chat_id, method.message_id))
            return True
        return True

    async def stream_content(self, *a, **kw):
        yield b""

    async def close(self):
        pass


def mk_bot(token):
    return Bot(token=token, session=FakeSession(),
               default=DefaultBotProperties(parse_mode=ParseMode.HTML))


def msg(uid, mid, text, bot_id_for_chat=None):
    u = User(id=uid, is_bot=False, first_name="Buyer", username=f"b{uid}")
    return Update(update_id=mid, message=Message(message_id=mid, date=datetime.now(),
                                                 chat=Chat(id=uid, type="private"), from_user=u, text=text))


async def main():
    from database.db import init_db, set_setting, get_setting, create_user
    from database.paydb import init_pay_db
    init_db()
    init_pay_db()
    from database import partners, pay_apps
    pay_apps.ensure_schema()
    from loader import dp
    from handlers import ALL_ROUTERS
    from handlers.middleware import UserContext
    mw = UserContext()
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    for r in ALL_ROUTERS:
        dp.include_router(r)

    from services import botpool, partner_runner
    main_bot = mk_bot("111111:TESTTOKEN")
    botpool.POOL.clear()
    botpool.register(main_bot, primary=True)

    MOD_GROUP = -1009990001
    set_setting("mod_chat_id", MOD_GROUP)
    set_setting("feat_partners", 1)

    OWNER = 777
    create_user(OWNER, "owner", "Owner", "ru", None)
    BUYER = 900111
    create_user(BUYER, "buyer", "Buyer", "ru", None)

    # --- 1. владелец создал зеркало: статус pending и зеркало зарегистрировано в пуле ---
    MBID = 555001
    ok = partners.add_bot(MBID, OWNER, "mirror_test_bot", "555001:TOKEN")
    check("зеркало создано", ok)
    check("статус pending (ждёт группу)", partners.get_bot(MBID)["status"] == "pending")
    mirror = mk_bot("555001:TOKEN")
    botpool.register(mirror)

    print("\n[1] Пользователь нажимает /start у ожидающего зеркала")
    SENT.clear()
    await dp.feed_update(mirror, msg(BUYER, 1, "/start"))
    loading = [s for s in SENT if s[0] == MBID and "Загрузка" in s[2]]
    check("сразу пришла «Загрузка контента» (1 раз)", len(loading) == 1, SENT)
    check("пользователь записан в greeted", any(g["user_id"] == BUYER for g in partners.greeted(MBID)))

    SENT.clear()
    await dp.feed_update(mirror, msg(BUYER, 2, "/start"))
    await dp.feed_update(mirror, msg(BUYER, 3, "привет"))
    check("повторные сообщения ничего не отправляют", not [s for s in SENT if s[0] == MBID], SENT)

    print("\n[2] Группа ещё не подключена — ничего не меняется")
    await partner_runner._pending_check([MBID])
    check("остаётся pending", partners.get_bot(MBID)["status"] == "pending")

    print("\n[3] Владелец добавил зеркало в группу — бот подключается сам")
    GROUP_MEMBERS.add(MBID)
    SENT.clear()
    DELETED.clear()
    await partner_runner._pending_check([MBID])
    check("статус стал active", partners.get_bot(MBID)["status"] == "active")
    check("«Загрузка» удалена у пользователя", any(d[1] == BUYER for d in DELETED), DELETED)
    lang_msg = [s for s in SENT if s[0] == MBID and s[1] == BUYER]
    check("пользователю отправлен выбор языка", len(lang_msg) == 1, SENT)
    check("владельцу пришло уведомление о подключении",
          any(s[1] == OWNER and "подключено" in s[2] for s in SENT), SENT)
    check("список ожидающих очищен", partners.greeted(MBID) == [])

    print("\n[4] После подключения зеркало работает обычным образом")
    SENT.clear()
    await dp.feed_update(mirror, msg(BUYER, 10, "/start"))
    texts = [s[2] for s in SENT if s[0] == MBID]
    check("на /start нет «Загрузки»", not any("Загрузка" in t for t in texts), texts)
    check("ответ обычного меню пришёл", len(texts) >= 1, texts)

    print("\n[5] Ручное подключение кнопкой владельца")
    MBID2 = 555002
    OWNER2 = 778                       # у одного владельца одно зеркало, берём второго
    create_user(OWNER2, "owner2", "Owner2", "ru", None)
    check("второе зеркало создано", partners.add_bot(MBID2, OWNER2, "mirror_two_bot", "555002:TOKEN"))
    botpool.register(mk_bot("555002:TOKEN"))
    GROUP_MEMBERS.discard(MBID2)
    ok2 = await partner_runner.activate(MBID2)
    check("ручная активация переводит в active", ok2 and partners.get_bot(MBID2)["status"] == "active")

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
