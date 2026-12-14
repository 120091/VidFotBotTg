"""Доля владельца зеркала от оплат: процент от звёзд в монетах, возврат её снимает.

Запуск из папки nexora:
    python tests/test_mirror_pay.py
"""
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_mirror_pay")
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

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {detail}")


def main():
    import asyncio
    from database.db import init_db, create_user, get_user, set_setting, get_setting, tx, conn_ctx
    from database.paydb import init_pay_db, record_received, get_payment, get_source
    from database import partners, shop, paydb
    init_db()
    init_pay_db()

    OWNER, BUYER = 6001, 6002
    create_user(OWNER, "owner", "Owner", "ru", None)
    create_user(BUYER, "buyer", "Buyer", "ru", None)
    MBID = 880001
    partners.add_bot(MBID, OWNER, "mirror_pay_bot", "880001:TOKEN")
    partners.activate(MBID)
    with tx() as c:
        c.execute("UPDATE users SET origin_bot_id = ? WHERE user_id = ?", (MBID, BUYER))

    def bal(uid):
        return get_user(uid)["coins"]

    print("[1] Настройки по умолчанию")
    check("доля по умолчанию 5%", float(get_setting("partner_pay_pct")) == 5)

    print("[2] Ссылка из зеркала несёт метку зеркала")
    from services import botpool
    from handlers import shop as hshop
    botpool.PRIMARY_ID = 1
    tok = botpool.CURRENT_BOT.set(MBID)
    link = hshop.pay_link("donate")
    botpool.CURRENT_BOT.reset(tok)
    check("ссылка из зеркала содержит _m<ID>", link.endswith(f"?start=donate_m{MBID}"), link)
    tok = botpool.CURRENT_BOT.set(1)
    check("ссылка из основного бота без метки", hshop.pay_link("donate").endswith("?start=donate"))
    botpool.CURRENT_BOT.reset(tok)

    print("[3] /start в Pay запоминает зеркало и сбрасывает его при входе из основного")
    import pay_bot as pb
    from aiogram import Bot
    from aiogram.types import Chat, Message, Update, User
    from datetime import datetime
    class Quiet(__import__("aiogram.client.session.base", fromlist=["BaseSession"]).BaseSession):
        async def make_request(self, bot, method, timeout=None):
            if type(method).__name__ == "SendMessage":
                return Message(message_id=5, date=datetime.now(), chat=Chat(id=method.chat_id, type="private"), text="x")
            if type(method).__name__ == "SendInvoice":
                return Message(message_id=6, date=datetime.now(), chat=Chat(id=method.chat_id, type="private"), text="x")
            return True
        async def stream_content(self, *a, **kw):
            yield b""
        async def close(self):
            pass
    pb.bot = Bot(token="222222:TESTTOKEN", session=Quiet())
    def start_update(text, mid):
        u = User(id=BUYER, is_bot=False, first_name="Buyer", username="buyer")
        return Update(update_id=mid, message=Message(message_id=mid, date=datetime.now(),
                      chat=Chat(id=BUYER, type="private"), from_user=u, text=text))
    asyncio.run(pb.dp.feed_update(pb.bot, start_update(f"/start donate_m{MBID}", 1)))
    check("Pay запомнил зеркало", get_source(BUYER) == MBID, get_source(BUYER))
    asyncio.run(pb.dp.feed_update(pb.bot, start_update("/start", 2)))
    check("вход из основного сбрасывает зеркало", get_source(BUYER) is None, get_source(BUYER))
    asyncio.run(pb.dp.feed_update(pb.bot, start_update(f"/start donate_m{MBID}", 3)))

    print("[4] Покупка 100 NC за 100 ⭐ из зеркала")
    owner_before = bal(OWNER)
    buyer_before = bal(BUYER)
    charge = "mirror-pay-100"
    record_received(BUYER, 100, charge, "nc", item_id=None, nc=100, source_bot_id=get_source(BUYER))
    pay = get_payment(charge)
    check("платёж записан с зеркалом-источником", pay["source_bot_id"] == MBID, pay.get("source_bot_id"))
    res = shop.fulfill(pay)
    check("покупатель получил свои монеты", bal(BUYER) - buyer_before >= 100, (bal(BUYER), buyer_before))
    gained = bal(OWNER) - owner_before
    check("владелец зеркала получил 5 NC (5% от 100 ⭐)", gained == 5, f"получил {gained}")

    print("[4b] Оплата из основного бота не даёт долю зеркалу, даже если пользователь пришёл из него")
    charge_main = "main-pay-100"
    record_received(BUYER, 100, charge_main, "nc", item_id=None, nc=100, source_bot_id=None)
    ob = bal(OWNER)
    shop.fulfill(get_payment(charge_main))
    check("доли нет", bal(OWNER) == ob, f"{bal(OWNER)} vs {ob}")

    print("[4c] Возврат снимает долю владельца")
    ok, info = shop.reverse(pay)
    check("возврат выполнен", ok, info)
    check("доля владельца снята", bal(OWNER) == owner_before, f"{bal(OWNER)} vs {owner_before}")

    print("[5] Процент меняется в админ-панели")
    set_setting("partner_pay_pct", 10)
    charge2 = "mirror-pay-200"
    owner_before2 = bal(OWNER)
    record_received(BUYER, 200, charge2, "nc", item_id=None, nc=200, source_bot_id=MBID)
    shop.fulfill(get_payment(charge2))
    check("при 10% владелец получает 20 NC за 200 ⭐", bal(OWNER) - owner_before2 == 20,
          f"получил {bal(OWNER) - owner_before2}")

    print("[6] Доля 0 — владелец ничего не получает")
    set_setting("partner_pay_pct", 0)
    owner_before3 = bal(OWNER)
    charge3 = "mirror-pay-300"
    record_received(BUYER, 300, charge3, "nc", item_id=None, nc=300, source_bot_id=MBID)
    shop.fulfill(get_payment(charge3))
    check("при 0% начислений нет", bal(OWNER) == owner_before3)

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
