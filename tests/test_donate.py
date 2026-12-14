"""Донат-кнопки: сумма в ⭐ → монеты, курс своей суммы, выдача при оплате.

Запуск из папки nexora:
    python tests/test_donate.py
"""
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_donate")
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
    from database.db import init_db, create_user, get_user, set_setting
    from database.paydb import init_pay_db, record_received, get_payment
    from database import donations, shop
    init_db()
    init_pay_db()
    U = 7001
    create_user(U, "donor", "Donor", "ru", None)

    print("[1] Стартовые кнопки и курс")
    pres = {p["stars"]: p["nc"] for p in donations.list_presets()}
    check("есть 4 стартовые кнопки", pres == {10: 10, 50: 55, 100: 120, 500: 650}, pres)
    check("своя сумма: 1 ⭐ = 1 NC", float(__import__("database.db", fromlist=["x"]).get_setting("donation_nc_per_star")) == 1)
    check("100 ⭐ по кнопке → 120 NC", donations.donation_nc(100) == 120)
    check("7 ⭐ своей суммой → 7 NC", donations.donation_nc(7) == 7)

    print("[2] Изменение кнопки в админке")
    p100 = [p for p in donations.list_presets() if p["stars"] == 100][0]
    donations.update_preset(p100["id"], nc=150)
    check("100 ⭐ теперь → 150 NC", donations.donation_nc(100) == 150)
    donations.update_preset(p100["id"], stars=200, nc=260)
    check("кнопку переименовали на 200 ⭐", donations.donation_nc(200) == 260 and donations.donation_nc(100) == 100)

    print("[3] Скрытие кнопки: сумма считается по курсу своей суммы")
    p50 = [p for p in donations.list_presets() if p["stars"] == 50][0]
    donations.update_preset(p50["id"], active=0)
    check("скрытая кнопка не показывается", all(p["stars"] != 50 for p in donations.list_presets(active_only=True)))
    check("50 ⭐ теперь по курсу (50 NC)", donations.donation_nc(50) == 50)

    print("[4] Добавление и защита от дублей")
    new_id = donations.add_preset(25, 30)
    check("добавили кнопку 25 ⭐ → 30 NC", donations.donation_nc(25) == 30)
    try:
        donations.add_preset(25, 40)
        check("дубль 25 ⭐ отклонён", False)
    except ValueError:
        check("дубль 25 ⭐ отклонён", True)
    try:
        donations.update_preset(new_id, stars=200)
        check("переименование на занятые 200 ⭐ отклонено", False)
    except ValueError:
        check("переименование на занятые 200 ⭐ отклонено", True)
    try:
        donations.add_preset(0, 5)
        check("0 ⭐ отклонено", False)
    except ValueError:
        check("0 ⭐ отклонено", True)
    check("удаление", donations.delete_preset(new_id) and donations.donation_nc(25) == 25)

    print("[5] Оплата доната выдаёт монеты по кнопке")
    charge = "donate-200"
    record_received(U, 200, charge, "support", item_id=None, nc=0)
    before = get_user(U)["coins"]
    shop.fulfill(get_payment(charge))
    got = get_user(U)["coins"] - before
    check("за 200 ⭐ выдано 260 NC", got == 260, f"выдано {got}")
    charge2 = "donate-7"
    record_received(U, 7, charge2, "support", item_id=None, nc=0)
    before2 = get_user(U)["coins"]
    shop.fulfill(get_payment(charge2))
    check("за 7 ⭐ своей суммой выдано 7 NC", get_user(U)["coins"] - before2 == 7)

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
