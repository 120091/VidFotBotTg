"""Крипто-оплата (Crypto Pay): счёт, опрос оплаты, без двойного начисления, без доли зеркал,
четыре тарифа VIP и однократное уведомление об окончании VIP.

Сеть не трогаем: вызовы Crypto Pay API подменяются. Запуск:
    python tests/test_crypto.py
"""
import asyncio
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_crypto")
if os.path.isdir(TMP):
    shutil.rmtree(TMP)
os.makedirs(TMP, exist_ok=True)
os.environ["NEXORA_DB"] = os.path.join(TMP, "nexora.db")
os.environ["NEXORA_PAY_DB"] = os.path.join(TMP, "nexora_pay.db")
os.environ["NEXORA_BACKUP_DIR"] = os.path.join(TMP, "backups")
os.environ["BOT_TOKEN"] = "111111:TESTTOKEN"
os.environ["PAY_BOT_TOKEN"] = "222222:TESTTOKEN"
os.environ["CRYPTO_PAY_TOKEN"] = "333333:FAKECRYPTOTOKEN"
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


STATUS = {}          # invoice_id -> статус, который «вернёт» CryptoBot
CREATED = []


async def fake_call(method, **params):
    if method == "createInvoice":
        inv = str(1000 + len(CREATED))
        CREATED.append(inv)
        STATUS[inv] = "active"
        return {"invoice_id": inv, "bot_invoice_url": f"https://t.me/CryptoBot?start=IV{inv}"}
    if method == "getInvoices":
        ids = [x for x in params["invoice_ids"].split(",") if x]
        return {"items": [{"invoice_id": int(i), "status": STATUS.get(i, "active")} for i in ids]}
    raise AssertionError(method)


async def main():
    from database.db import init_db, create_user, get_user, set_setting, get_balance
    from database import paydb, shop
    from services import crypto_pay, plans
    init_db()
    paydb.init_pay_db()
    crypto_pay.ensure_schema()
    set_setting("crypto_enabled", 1)
    set_setting("crypto_usd_per_star", 0.02)
    set_setting("crypto_bonus_pct", 10)
    set_setting("purchases_enabled", 1)
    crypto_pay.call = fake_call          # подмена сети

    import pay_bot                        # импорт после настройки окружения
    sent = []

    async def fake_tell(uid, text):
        sent.append((uid, text))
    pay_bot.tell_user = fake_tell

    async def fake_owners(text):
        sent.append(("owners", text))
    pay_bot.notify_owners = fake_owners

    U = 8001
    create_user(U, "buyer", "Buyer", "ru", None)

    print("[1] Расчёты и настройки")
    check("крипта включена", crypto_pay.enabled())
    check("50 ⭐ = $1.00", crypto_pay.usd_for_stars(50) == 1.0)
    check("$2 = 100 ⭐-эквивалент", crypto_pay.stars_for_usd(2) == 100)
    check("бонус 10% от 100 NC = 110", crypto_pay.bonus_nc(100) == 110)

    print("[2] Тарифы VIP: четыре")
    keys = [p["key"] for p in plans.plans()]
    check("ровно 4 тарифа", keys == ["week", "m1", "m3", "m12"], keys)

    print("[3] Счёт на пополнение монет")
    pkg = shop.list_packages(True)[0]
    before = get_balance(U)
    nc = crypto_pay.bonus_nc(pkg["nc"])
    inv = await crypto_pay.create_invoice(U, "nc", pkg["id"], nc, 0, pkg["stars"],
                                          crypto_pay.usd_for_stars(pkg["stars"]), "test")
    check("счёт создан", inv["invoice_id"] in CREATED)
    check("ссылка на оплату есть", inv["url"].startswith("https://t.me/CryptoBot"))
    check("счёт активен", crypto_pay.get_invoice(inv["invoice_id"])["status"] == "active")

    print("[4] Опрос: оплаты ещё нет — ничего не выдаём")
    n = await crypto_pay.poll_once(pay_bot.crypto_paid)
    check("без оплаты 0 выдач", n == 0 and get_balance(U) == before)

    print("[5] Оплата прошла — выдача один раз")
    STATUS[inv["invoice_id"]] = "paid"
    n = await crypto_pay.poll_once(pay_bot.crypto_paid)
    check("одна оплата обработана", n == 1)
    check("монеты выданы с бонусом", get_balance(U) == before + nc, f"{get_balance(U)} vs {before + nc}")
    check("счёт отмечен оплаченным", crypto_pay.get_invoice(inv["invoice_id"])["status"] == "paid")
    check("платёж в журнале Pay", paydb.get_payment(f"cb:{inv['invoice_id']}")["status"] == "fulfilled")
    check("пользователю отправлено сообщение", any(u == U for u, _ in sent))
    check("владельцу отправлено сообщение", any(u == "owners" for u, _ in sent))

    print("[6] Повторный опрос не начисляет второй раз")
    n2 = await crypto_pay.poll_once(pay_bot.crypto_paid)
    check("повтор ничего не обработал", n2 == 0)
    check("монеты не удвоились", get_balance(U) == before + nc)
    check("повторная выдача по тому же счёту ничего не даёт",
          await pay_bot.crypto_paid(crypto_pay.get_invoice(inv["invoice_id"])) is None
          and get_balance(U) == before + nc)

    print("[7] VIP за крипту")
    plan = plans.by_days(30)
    inv_v = await crypto_pay.create_invoice(U, "vip", None, 0, plan["days"], plan["stars"],
                                            crypto_pay.usd_for_stars(plan["stars"]), "vip")
    STATUS[inv_v["invoice_id"]] = "paid"
    await crypto_pay.poll_once(pay_bot.crypto_paid)
    from database.db import vip_info
    check("VIP выдан после оплаты криптой", vip_info(U)["active"])

    print("[8] Донат своей суммой в USDT")
    inv_d = await crypto_pay.create_invoice(U, "support", None, 0, 0, crypto_pay.stars_for_usd(5),
                                            5.0, "donate")
    STATUS[inv_d["invoice_id"]] = "paid"
    await crypto_pay.poll_once(pay_bot.crypto_paid)
    pay = paydb.get_payment(f"cb:{inv_d['invoice_id']}")
    check("донат записан как поддержка на 250 ⭐-эквивалент",
          pay and pay["kind"] == "support" and pay["amount"] == 250, pay)

    print("[9] Счёт, который не оплатили за час, помечается expired")
    inv_e = await crypto_pay.create_invoice(U, "support", None, 0, 0, 50, 1.0, "x")
    STATUS[inv_e["invoice_id"]] = "expired"
    await crypto_pay.poll_once(pay_bot.crypto_paid)
    check("статус expired", crypto_pay.get_invoice(inv_e["invoice_id"])["status"] == "expired")

    print("[10] Окончание VIP: одно уведомление, и только один раз")
    U2 = 8002
    create_user(U2, "olduser", "Old", "en", None)
    from database.db import conn_ctx, DT_FMT, utcnow
    from datetime import timedelta
    past = (utcnow() - timedelta(days=2)).strftime(DT_FMT)
    with conn_ctx() as c:
        c.execute("UPDATE users SET vip_until = ? WHERE user_id = ?", (past, U2))
    sent.clear()
    await pay_bot.vip_expiry_once()          # первый запуск: тихо помечаем старые
    check("при первом запуске старые не рассылаем", not any(u == U2 for u, _ in sent))
    fresh = (utcnow() - timedelta(minutes=5)).strftime(DT_FMT)
    with conn_ctx() as c:
        c.execute("UPDATE users SET vip_until = ? WHERE user_id = ?", (fresh, U2))
    await pay_bot.vip_expiry_once()
    got = [t for u, t in sent if u == U2]
    check("после окончания ровно одно сообщение", len(got) == 1, got)
    check("текст про окончание VIP (ru/en)", bool(got) and
          ("У вас закончился VIP" in got[0] or "Your VIP has expired" in got[0]), got)
    await pay_bot.vip_expiry_once()
    check("повторно не пишем", len([t for u, t in sent if u == U2]) == 1)

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception:
        traceback.print_exc()
        sys.exit(2)
