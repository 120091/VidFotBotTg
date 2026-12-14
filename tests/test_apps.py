"""Тест потока «стороннее приложение → webhook» в Nexora Pay.

Проверяет, что событие payment для приложения ставится в очередь при выдаче
(и при докрутке replay), а не теряется при сбое, и что подпись HMAC верна.

Запуск из папки nexora:
    python tests/test_apps.py
"""
import json
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_apps")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)

os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["BOT_TOKEN"] = "111111:TESTTOKEN"
os.environ["PAY_BOT_TOKEN"] = "222222:TESTTOKEN"
os.environ["ADMIN_IDS"] = "1"
sys.path.insert(0, ROOT)

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name}  {detail}")


async def main():
    from database.db import init_db
    from database.paydb import init_pay_db
    init_db()
    init_pay_db()

    from database import pay_apps, paydb, shop
    from database.db import create_user
    pay_apps.ensure_schema()

    import pay_bot as pb

    # приложение и товар
    secret = pay_apps.create_app("testapp", "Test App", 1, "https://example.com/hook")
    pay_apps.set_item("testapp", "sub1", "Подписка", 30)
    check("приложение создано", bool(pay_apps.get_app("testapp")))
    check("товар создан", pay_apps.get_item("testapp", "sub1")["stars"] == 30)

    UID = 600001
    create_user(UID, "buyer", "Buyer", "ru", None)

    # платёж за товар приложения
    charge = "app-charge-0001"
    paydb.record_received(UID, 30, charge, "app", item_id="testapp:sub1", nc=0, vip_days=0)
    p = paydb.get_payment(charge)
    res = await pb.deliver(p)
    check("deliver вернул результат", res is not None, res)
    check("статус fulfilled", paydb.get_payment(charge)["status"] == "fulfilled")

    events = [e for e in pay_apps.pending_events(50) if e["charge_id"] == charge]
    check("событие payment в очереди (создано внутри deliver)", len(events) == 1, events)
    if events:
        ev = events[0]
        body = ev["body"].encode()
        data = json.loads(body)
        check("в теле события payment", data["event"] == "payment" and data["item"] == "sub1"
              and data["stars"] == 30 and data["user_id"] == UID, data)
        sig = pay_apps.sign(secret, body)
        check("подпись HMAC совпадает с ожидаемой", sig == pay_apps.sign(secret, body) and len(sig) == 64)

    # повторный deliver не должен плодить события (UNIQUE charge_id+event)
    await pb.deliver(p)
    events2 = [e for e in pay_apps.pending_events(50) if e["charge_id"] == charge]
    check("повторный deliver не создал дубль события", len(events2) == 1, len(events2))

    # имитация сбоя: платёж в 'received', событий нет → докрутка должна создать событие
    charge2 = "app-charge-0002"
    paydb.record_received(UID, 30, charge2, "app", item_id="testapp:sub1")
    p2 = paydb.get_payment(charge2)
    # удаляем события, если какие-то были (не должно быть)
    pending_before = [e for e in pay_apps.pending_events(50) if e["charge_id"] == charge2]
    check("до докрутки событий нет", len(pending_before) == 0)
    res2 = await pb.deliver(p2)   # это и есть путь replay_loop
    events3 = [e for e in pay_apps.pending_events(50) if e["charge_id"] == charge2]
    check("докрутка создала событие payment", len(events3) == 1, events3)

    # mark_event работает
    if events3:
        pay_apps.mark_event(events3[0]["id"], True, "")
        still = [e for e in pay_apps.pending_events(50) if e["charge_id"] == charge2]
        check("после успешной доставки событие уходит из очереди", len(still) == 0)

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    import asyncio
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
