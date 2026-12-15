"""Крипто-оплата через Crypto Pay (@CryptoBot): счёт в USDT, выдача после оплаты.

* Деньги идут на кошелёк владельца приложения Crypto Pay (токен CRYPTO_PAY_TOKEN в .env).
* Доля зеркал здесь НЕ начисляется: доля владельцу зеркала — только от Stars.
* Подтверждение оплаты — опросом getInvoices (вебхук не нужен, сервер не обязан
  быть открыт в интернет). Счёт, который не оплачен за час, помечается expired.
* Выдача товара идёт через ту же базу и те же функции, что и у Stars (paydb.record_received,
  deliver в pay_bot), поэтому повторный опрос ничего не начислит дважды.
"""
import aiohttp

import config
from database import paydb
from database.db import get_setting

INVOICE_TTL = 3600          # секунд, сколько действует счёт
POLL_CHUNK = 90             # максимум id в одном запросе getInvoices


class CryptoError(RuntimeError):
    pass


# ---------- настройки и расчёты ----------

def enabled():
    return bool(config.CRYPTO_PAY_TOKEN) and bool(int(get_setting("crypto_enabled") or 0))


AUTO_FLAG = "crypto_autoenabled"


def autoconfigure():
    """Первый запуск с настроенным токеном сразу включает крипту в Pay.

    Значение ``crypto_enabled`` потом меняется только из GOD PANEL: маркер
    пишется один раз, поэтому решение админа не перетирается при рестарте.
    """
    if not config.CRYPTO_PAY_TOKEN:
        return False
    from database.db import conn_ctx, set_setting

    with conn_ctx() as conn:
        row = conn.execute("SELECT value FROM schema_info WHERE key = ?", (AUTO_FLAG,)).fetchone()
    if row is not None:
        return False
    set_setting("crypto_enabled", 1)
    with conn_ctx() as conn:
        conn.execute(
            "INSERT INTO schema_info (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (AUTO_FLAG, "1"),
        )
    return True


def usd_per_star():
    """Сколько USD стоит 1 ⭐ в расчётах для крипты. Меняется в админке."""
    try:
        return max(0.0001, float(get_setting("crypto_usd_per_star") or 0.02))
    except (TypeError, ValueError):
        return 0.02


def usd_for_stars(stars):
    return round(int(stars) * usd_per_star(), 2)


def stars_for_usd(usd):
    """Звёзды-эквивалент суммы в USD: по нему считаются монеты за донат и доля."""
    return max(1, round(float(usd) / usd_per_star()))


def bonus_nc(nc):
    """Бонус за оплату криптой: +N% монет сверху (в админке, по умолчанию 10%)."""
    pct = int(float(get_setting("crypto_bonus_pct") or 0))
    nc = int(nc)
    return nc + nc * pct // 100 if pct > 0 and nc > 0 else nc


def bonus_pct():
    return int(float(get_setting("crypto_bonus_pct") or 0))


def usd_limits():
    lo = float(get_setting("crypto_min_usd") or 1)
    hi = float(get_setting("crypto_max_usd") or 2000)
    return lo, hi


def asset():
    return (get_setting("crypto_asset") or "USDT").upper()


# ---------- API ----------

def _base():
    return "https://testnet-pay.crypt.bot/api/" if config.CRYPTO_PAY_TESTNET else "https://pay.crypt.bot/api/"


async def call(method, **params):
    """Один запрос к Crypto Pay API. Токен — только из .env, в логи не выводится."""
    if not config.CRYPTO_PAY_TOKEN:
        raise CryptoError("CRYPTO_PAY_TOKEN не задан в .env")
    headers = {"Crypto-Pay-API-Token": config.CRYPTO_PAY_TOKEN}
    payload = {k: v for k, v in params.items() if v is not None}
    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(timeout=timeout) as s:
        async with s.post(_base() + method, json=payload, headers=headers) as r:
            data = await r.json(content_type=None)
    if not isinstance(data, dict) or not data.get("ok"):
        raise CryptoError(str((data or {}).get("error", "unknown")) if isinstance(data, dict) else "bad reply")
    return data["result"]


# ---------- база счетов (nexora_pay.db) ----------

def ensure_schema():
    with paydb.pay_conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS crypto_invoices (
            invoice_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
            item_id INTEGER, nc INTEGER DEFAULT 0, vip_days INTEGER DEFAULT 0,
            stars_eq INTEGER NOT NULL, usd TEXT NOT NULL, asset TEXT,
            status TEXT NOT NULL DEFAULT 'active', url TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, paid_at TIMESTAMP)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_cr_status ON crypto_invoices(status)")
        c.execute("""CREATE TABLE IF NOT EXISTS vip_notified (
            user_id INTEGER PRIMARY KEY, until TEXT, at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("CREATE TABLE IF NOT EXISTS pay_meta (k TEXT PRIMARY KEY, v TEXT)")


def get_invoice(invoice_id):
    with paydb.pay_conn() as c:
        r = c.execute("SELECT * FROM crypto_invoices WHERE invoice_id = ?", (str(invoice_id),)).fetchone()
        return dict(r) if r else None


def user_invoices(user_id, limit=10):
    """Последние крипто-счета пользователя — для истории в админ-карточке."""
    with paydb.pay_conn() as c:
        rows = c.execute("SELECT * FROM crypto_invoices WHERE user_id = ? "
                         "ORDER BY created_at DESC LIMIT ?", (int(user_id), int(limit))).fetchall()
        return [dict(r) for r in rows]


def active_invoices(only=None):
    with paydb.pay_conn() as c:
        if only:
            qmarks = ",".join("?" * len(only))
            rows = c.execute(f"SELECT * FROM crypto_invoices WHERE status = 'active' "
                             f"AND invoice_id IN ({qmarks})", [str(x) for x in only]).fetchall()
        else:
            rows = c.execute("SELECT * FROM crypto_invoices WHERE status = 'active'").fetchall()
        return [dict(r) for r in rows]


def set_status(invoice_id, status):
    with paydb.pay_conn() as c:
        c.execute("UPDATE crypto_invoices SET status = ?, paid_at = CASE WHEN ? = 'paid' "
                  "THEN CURRENT_TIMESTAMP ELSE paid_at END WHERE invoice_id = ?",
                  (status, status, str(invoice_id)))


# ---------- счёт и опрос ----------

async def create_invoice(user_id, kind, item_id, nc, vip_days, stars_eq, usd, title):
    """Создаёт счёт в USDT. Возвращает dict с invoice_id и url для кнопки «Оплатить»."""
    res = await call("createInvoice", currency_type="crypto", asset=asset(),
                     amount=f"{float(usd):.2f}", description=str(title)[:1000],
                     expires_in=INVOICE_TTL, payload=f"{kind}:{int(user_id)}")
    inv_id = str(res["invoice_id"])
    url = res.get("bot_invoice_url") or res.get("pay_url") or ""
    with paydb.pay_conn() as c:
        c.execute("""INSERT INTO crypto_invoices (invoice_id, user_id, kind, item_id, nc, vip_days,
                     stars_eq, usd, asset, status, url)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)""",
                  (inv_id, int(user_id), kind, item_id, int(nc), int(vip_days), int(stars_eq),
                   f"{float(usd):.2f}", asset(), url))
    return {"invoice_id": inv_id, "url": url, "usd": f"{float(usd):.2f}", "asset": asset()}


async def statuses(ids):
    """Статусы счетов: {invoice_id: 'active' | 'paid' | 'expired' | ...}."""
    out = {}
    for i in range(0, len(ids), POLL_CHUNK):
        chunk = ids[i:i + POLL_CHUNK]
        res = await call("getInvoices", invoice_ids=",".join(str(x) for x in chunk))
        items = res.get("items", []) if isinstance(res, dict) else (res or [])
        for it in items:
            out[str(it.get("invoice_id"))] = it.get("status")
    return out


async def poll_once(on_paid, only=None):
    """Проверяет активные счета. on_paid(row) выдаёт товар; при ошибке счёт остаётся активным
    и будет проверен снова (выдача идемпотентна). Возвращает число оплаченных счетов."""
    rows = active_invoices(only)
    if not rows:
        return 0
    st = await statuses([r["invoice_id"] for r in rows])
    paid = 0
    for r in rows:
        s = st.get(r["invoice_id"])
        if s == "paid":
            await on_paid(r)              # сначала выдача, потом статус: сбой не потеряет оплату
            set_status(r["invoice_id"], "paid")
            paid += 1
        elif s == "expired":
            set_status(r["invoice_id"], "expired")
    return paid
