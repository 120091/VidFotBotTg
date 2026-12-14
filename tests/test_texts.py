"""Редактор текстов: правка из админки, проверка плейсхолдеров, откат, все языки переведены.

Запуск из папки nexora:
    python tests/test_texts.py
"""
import os
import shutil
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TMP = os.path.join(HERE, "_tmp_texts")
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
    from database.db import init_db
    init_db()
    from services import i18n, texts

    print("[1] Все языки полностью переведены")
    for code in ("es", "pt", "de", "tr", "ja"):
        missing = [k for k in i18n.STRINGS["ru"] if k not in i18n.STRINGS[code]]
        check(f"{code}: нет пропущенных строк", not missing, missing[:5])
    bad = []
    for code in i18n.STRINGS:
        for k, v in i18n.STRINGS[code].items():
            ref = i18n.STRINGS["ru"].get(k)
            if ref and texts.placeholders(ref) != texts.placeholders(v):
                bad.append((code, k))
    check("плейсхолдеры переводов совпадают с русским", not bad, bad[:5])
    check("cmd_reindex удалён", not any("reindex" in k for k in i18n.STRINGS["ru"]))

    print("[2] Правка из админки действует")
    base = i18n.t("ru", "no_funds", price=5, balance=1)
    ok, _ = texts.check("ru", "no_funds", "Новый текст: {price} NC, у тебя {balance}")
    check("правка с теми же плейсхолдерами принимается", ok)
    texts.set_text("ru", "no_funds", "Новый текст: {price} NC, у тебя {balance}")
    check("t() отдаёт правку", i18n.t("ru", "no_funds", price=5, balance=1) == "Новый текст: 5 NC, у тебя 1",
          i18n.t("ru", "no_funds", price=5, balance=1))
    check("правка другого языка не влияет", i18n.t("en", "no_funds", price=5, balance=1)
          == i18n.base_text("en", "no_funds").format(price=5, balance=1))
    check("variants() видит правку (кнопки меню)", "Новый текст: {price} NC, у тебя {balance}" in i18n.variants("no_funds"))
    check("is_overridden", texts.is_overridden("ru", "no_funds"))

    print("[3] Проверка плейсхолдеров")
    ok, msg = texts.check("ru", "no_funds", "Без плейсхолдеров")
    check("без {price} и {balance} — отказ", not ok and "{price}" in msg, msg)
    ok, _ = texts.check("ru", "no_funds", "   ")
    check("пустой текст — отказ", not ok)
    ok, _ = texts.check("ru", "no_funds", "x" * 4000 + " {price} {balance}")
    check("слишком длинный — отказ", not ok)

    print("[4] Сохранение переживает перезапуск (load из базы)")
    i18n.OVERRIDES.clear()
    check("после очистки кэша правки нет", i18n.t("ru", "no_funds", price=5, balance=1) != "Новый текст: 5 NC, у тебя 1")
    texts.load()
    check("load() возвращает правку из базы", i18n.t("ru", "no_funds", price=5, balance=1) == "Новый текст: 5 NC, у тебя 1")

    print("[5] Возврат стандартного текста")
    removed = texts.reset("ru", "no_funds")
    check("reset удаляет правку", removed == 1 and not texts.is_overridden("ru", "no_funds"))
    check("после reset снова стандартный", i18n.t("ru", "no_funds", price=5, balance=1) == base)

    print("[6] Кнопки меню не сломаны: btn_* без правок находятся")
    check("variants() для btn_shop_nc не пуст", bool(i18n.variants("btn_shop_nc")))

    print(f"\n===== ИТОГО: {PASS} прошло, {FAIL} провалено =====")
    return FAIL


if __name__ == "__main__":
    try:
        sys.exit(1 if main() else 0)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
