"""Интеграционный тест платежной логики Nexora Pay (без реального Telegram).

Запуск из папки nexora:
    python tests/test_payments.py

Создаёт временные базы в tests/_tmp/, проверяет:
  * выдачу NC / VIP / доната и их идемпотентность (повторный deliver не начисляет дважды);
  * откат при возврате (reverse) и повторный возврат;
  * validate_item: цена пересчитывается из БД, подделка суммы отклоняется;
  * record_received: повторный charge_id не создаёт вторую запись.
"""
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)

os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ.setdefault("BOT_TOKEN", "111111:TESTTOKEN")
os.environ.setdefault("PAY_BOT_TOKEN", "222222:TESTTOKEN")
os.environ.setdefault("ADMIN_IDS", "1")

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


def main():
    from database.db import init_db
    from database.paydb import init_pay_db
    init_db()
    init_pay_db()

    from database import paydb, shop
    from database.db import create_user, get_balance, vip_info, set_setting
    from services import plans

    UID = 500001

    # ---------- пакет NC ----------
    print("\n[1] Покупка NC")
    pid = shop.add_package(100, 50)
    pkg = shop.get_package(pid)
    check("пакет создан", pkg and pkg["nc"] == 100 and pkg["stars"] == 50)

    create_user(UID, "tester", "Tester", "ru", None)
    # стартовый бонус по умолчанию — 100 NC
    start_bal = get_balance(UID)
    print(f"  (стартовый баланс: {start_bal})")

    charge = "test-charge-nc-1"
    rec = paydb.record_received(UID, 50, charge, "nc", item_id=pid, nc=100)
    check("record_received создал запись", rec is not None)
    pay = paydb.get_payment(charge)
    check("статус received", pay["status"] == "received")

    res = shop.fulfill(pay)
    check("fulfill выдал 100 NC", res["done"] and res["nc"] == 100, res)
    check("баланс +100", get_balance(UID) == start_bal + 100)

    # идемпотентность: повторный вызов ничего не начисляет
    res2 = shop.fulfill(pay)
    check("повторный fulfill ничего не начислил", not res2["done"] and res2["nc"] == 0, res2)
    check("баланс не изменился", get_balance(UID) == start_bal + 100)

    # повторный record_received с тем же charge_id
    dup = paydb.record_received(UID, 50, charge, "nc", item_id=pid, nc=100)
    check("дубль charge_id отклонён", dup is None)

    # ---------- возврат NC ----------
    print("\n[2] Возврат покупки NC")
    ok, info = shop.reverse(pay)
    check("reverse прошёл", ok, info)
    check("баланс вернулся", get_balance(UID) == start_bal)
    ok2, info2 = shop.reverse(pay)
    check("повторный reverse отклонён", not ok2, info2)
    check("баланс не изменился после 2-го reverse", get_balance(UID) == start_bal)

    # ---------- VIP ----------
    print("\n[3] Покупка VIP")
    plan = plans.by_days(30)
    check("тариф на 30 дней найден", plan is not None, plans.plans())
    if plan:
        charge_vip = "test-charge-vip-1"
        rec = paydb.record_received(UID, plan["stars"], charge_vip, "vip", vip_days=plan["days"])
        check("VIP-платёж записан", rec is not None)
        pv = paydb.get_payment(charge_vip)
        r1 = shop.fulfill(pv)
        check("VIP выдан", r1["done"] and r1["vip_until"] is not None, r1)
        info_v = vip_info(UID)
        check("VIP активен", info_v["active"])
        until1 = info_v["until"]

        r2 = shop.fulfill(pv)
        check("повторный VIP-fulfill без начисления", not r2["done"] and r2["vip_until"] is None, r2)
        check("срок VIP не сдвинулся", vip_info(UID)["until"] == until1)

        # ---------- возврат VIP ----------
        print("\n[4] Возврат VIP")
        ok, msg = shop.reverse(pv)
        check("reverse VIP прошёл", ok, msg)
        check("VIP снят", not vip_info(UID)["active"])
        # повторный reverse VIP: дни снимать уже не с чего, но функция не должна падать
        ok2, msg2 = shop.reverse(pv)
        check("повторный reverse VIP не падает", isinstance(ok2, bool), msg2)

    # ---------- донат ----------
    print("\n[5] Донат")
    set_setting("donation_nc_per_star", 2)
    charge_d = "test-charge-don-1"
    rec = paydb.record_received(UID, 25, charge_d, "support")
    pd_ = paydb.get_payment(charge_d)
    bal_before = get_balance(UID)
    rd = shop.fulfill(pd_)
    check("донат выдал бонус 50 NC (25⭐ × 2)", rd["done"] and rd["nc"] == 50, rd)
    check("баланс +50", get_balance(UID) == bal_before + 50)
    rd2 = shop.fulfill(pd_)
    check("повторный донат не начисляет", rd2["nc"] == 0, rd2)
    ok, msg = shop.reverse(pd_)
    check("возврат доната прошёл", ok, msg)
    check("баланс вернулся", get_balance(UID) == bal_before)

    # ---------- валидация цены ----------
    print("\n[6] Валидация счёта (validate_item)")
    # импортируем чисту функцию из pay_bot без запуска бота
    import importlib.util
    spec = importlib.util.spec_from_file_location("pay_bot_test", os.path.join(ROOT, "pay_bot.py"))
    pay_bot = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(pay_bot)
    except SystemExit:
        pass

    parsed = pay_bot.parse_payload(f"nc:{pid}:100:50")
    check("parse nc", parsed == ("nc", pid, 100, 0, 50), parsed)
    check("цена совпадает → True", pay_bot.validate_item(parsed, 50) is True)
    check("подмена суммы → False", pay_bot.validate_item(parsed, 1) is False)
    check("подмена количества NC → False",
          pay_bot.validate_item(pay_bot.parse_payload(f"nc:{pid}:999:50"), 50) is False)

    if plan:
        pv2 = pay_bot.parse_payload(f"vip:{plan['days']}:{plan['stars']}")
        check("vip принимается", pay_bot.validate_item(pv2, plan["stars"]) is True)
        check("vip с чужой ценой отклоняется", pay_bot.validate_item(pv2, 1) is False)

    pd2 = pay_bot.parse_payload("support:25")
    check("донат 25⭐ в лимитах", pay_bot.validate_item(pd2, 25) is True)

    # выключаем покупки → всё отклоняется
    set_setting("purchases_enabled", 0)
    check("покупки выключены → False", pay_bot.validate_item(parsed, 50) is False)
    set_setting("purchases_enabled", 1)

    # ---------- невыданные платежи ----------
    print("\n[7] Докрутка невыданных (replay)")
    charge_p = "test-charge-nc-pending"
    paydb.record_received(UID, 50, charge_p, "nc", item_id=pid, nc=100)
    un = paydb.unfulfilled()
    check("невыданный платёж в очереди", any(p["charge_id"] == charge_p for p in un))
    p_pending = paydb.get_payment(charge_p)
    rp = shop.fulfill(p_pending)
    check("докрутка выдала NC", rp["done"] and rp["nc"] == 100, rp)
    paydb.set_status(charge_p, "fulfilled", "")
    un2 = paydb.unfulfilled()
    check("после выдачи очередь пуста", not any(p["charge_id"] == charge_p for p in un2))

    # ---------- статистика ----------
    print("\n[8] Статистика")
    st = paydb.pay_stats()
    check("статистика считается", isinstance(st, dict) and "stars" in st, st)
    print(f"  (stats: {st})")

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
