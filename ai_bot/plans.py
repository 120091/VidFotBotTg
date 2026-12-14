"""Лимиты и тарифы. Владельцы без ограничений. Всё про деньги — здесь и в db.py."""
import config
import db

# суточные лимиты: text — сообщения, heavy — голос/фото/видео/файлы/документы, image — генерация картинок
LIMITS = {"free": {"text": 20, "heavy": 4, "image": 2},
          "plus": {"text": 150, "heavy": 30, "image": 10},
          "pro": {"text": 600, "heavy": 120, "image": 40}}
# какие модели открыты на тарифе
MODELS_BY_TIER = {"free": {"auto", "fast"}, "plus": {"auto", "fast", "smart", "gemini", "nvidia"},
                  "pro": {"auto", "fast", "smart", "gemini", "nvidia", "think"}}
BASE_STARS = {"plus": 150, "pro": 400}       # цена за 30 дней
# (ключ, дни, коэффициент цены, бонусные дни)
TERMS = (("week", 7, 0.40, 0), ("m1", 30, 1.0, 0), ("m3", 90, 2.6, 7), ("m6", 180, 4.8, 21), ("m12", 365, 8.6, 60))
REF_BONUS = 10                               # бонусных запросов за приглашённого


def is_owner(uid):
    return uid in config.OWNER_IDS


def sale():
    try:
        return max(0, min(90, int(float(db.setting("sale_pct", 0)))))
    except ValueError:
        return 0


def offers(tier):
    base, off = BASE_STARS[tier], sale()
    out = []
    for key, days, k, bonus in TERMS:
        regular = max(1, round(base * days / 30))
        final = max(1, round(round(base * k) * (100 - off) / 100))
        out.append({"tier": tier, "key": key, "days": days + bonus, "bonus": bonus, "stars": final,
                    "old": regular if regular > final else None,
                    "off": round(100 - final * 100 / regular) if regular > final else 0})
    return out


def find_offer(tier, days, stars):
    if tier not in BASE_STARS:
        return None
    return next((o for o in offers(tier) if o["days"] == days and o["stars"] == stars), None)


def limit_for(u, kind):
    return LIMITS[db.active_tier(u)][kind]


def check(u, kind):
    """(можно ли, сколько осталось). Бонусные запросы тратятся после дневного лимита."""
    if is_owner(u["user_id"]):
        return True, 10 ** 6
    left = limit_for(u, kind) - db.used(u["user_id"], kind)
    if left > 0:
        return True, left
    return (u.get("bonus", 0) or 0) > 0 and kind != "image", 0


def consume(u, kind):
    """Списывает запрос; возвращает 'day' | 'bonus' | 'owner'."""
    uid = u["user_id"]
    if is_owner(uid):
        return "owner"
    if limit_for(u, kind) - db.used(uid, kind) > 0:
        db.add_usage(uid, kind)
        return "day"
    with db.conn() as c:
        c.execute("UPDATE users SET bonus=MAX(0,bonus-1) WHERE user_id=?", (uid,))
    return "bonus"


def refund(u, how, kind):
    uid = u["user_id"]
    if how == "day":
        db.give_back(uid, kind)
    elif how == "bonus":
        with db.conn() as c:
            c.execute("UPDATE users SET bonus=bonus+1 WHERE user_id=?", (uid,))


def model_allowed(u, model):
    return is_owner(u["user_id"]) or model in MODELS_BY_TIER[db.active_tier(u)]
