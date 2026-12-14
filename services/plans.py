"""Тарифы VIP: неделя / 1 / 3 / 6 / 12 мес. Цена от базовой (vip_price_stars за 30 дней).

Чем длиннее срок — тем выгоднее и тем больше дней в подарок; общая акция
`sale_pct` даёт зачёркнутую старую цену и новую рядом.
"""
from database.db import get_setting

# (название, оплаченных дней, коэффициент к базовой цене, бонусных дней)
_TIERS = (("week", 7, 0.40, 0), ("m1", 30, 1.0, 0), ("m3", 90, 2.6, 7), ("m12", 365, 8.6, 60))
NAMES = {"ru": {"week": "Неделя", "m1": "1 месяц", "m3": "3 месяца", "m12": "12 месяцев"},
         "en": {"week": "1 week", "m1": "1 month", "m3": "3 months", "m12": "12 months"}}


def _int(key, default=0):
    try:
        return int(float(get_setting(key) or default))
    except (TypeError, ValueError):
        return default


def plans():
    base = max(1, _int("vip_price_stars", 300))
    sale = max(0, min(90, _int("sale_pct")))
    out = []
    for key, days, k, bonus in _TIERS:
        regular = max(1, round(base * days / 30))          # «как если бы покупали помесячно»
        price = max(1, round(base * k))
        final = max(1, round(price * (100 - sale) / 100))
        out.append({"key": key, "days": days + bonus, "paid_days": days, "bonus": bonus,
                    "old": regular if regular > final else None, "stars": final,
                    "off": round(100 - final * 100 / regular) if regular > final else 0})
    return out


def by_days(total_days):
    return next((p for p in plans() if p["days"] == total_days), None)


def price_line(p):
    """«<s>600⭐</s> 460⭐» либо просто «460⭐»."""
    return f"<s>{p['old']}⭐</s> <b>{p['stars']}⭐</b>" if p["old"] else f"<b>{p['stars']}⭐</b>"
