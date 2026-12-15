"""Authenticated maintenance / setup endpoint for Vercel.

Authorised either by the ``Authorization: Bearer $CRON_SECRET`` header that
Vercel Cron Jobs send automatically, or by a short-lived ``SETUP_TOKEN`` passed
as the ``token`` query parameter (used only for one-off provisioning from a
browser, and removed from the project once setup is finished).

Jobs
----
``job`` (query parameter, optional)
    ``auto`` (default) — periodic maintenance: scheduler tick + Pay maintenance.
    ``env``            — report which required variables are present (names only).
    ``ping``           — prove the function is reachable and authorised.
    ``db``             — connect to the database and count its tables.
    ``init``           — build the runtime and create the database schema.
    ``status``         — read-only: DB tables plus Telegram webhook state.
    ``webhooks``       — register Telegram webhooks (``mode=set``, default) or
                         remove them (``mode=delete``) for rollback.

Diagnostic jobs answer with HTTP 200 and an ``ok`` flag so the result survives
proxies that hide error bodies; the failing stage and the exception *type* are
reported, never the exception text (it may embed the database URL).
"""
from __future__ import annotations

import hmac
import json
import os
import random
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE_URL = "https://nexora-main-pay.vercel.app"

REQUIRED_ENV = (
    "NEXORA_DATABASE_URL",
    "BOT_TOKEN",
    "PAY_BOT_TOKEN",
    "ADMIN_IDS",
    "MAIN_WEBHOOK_SECRET",
    "PAY_WEBHOOK_SECRET",
    "CRON_SECRET",
)

_STAGE = {"name": "bootstrap"}


def _bearer_ok(header_value: str, secret: str) -> bool:
    return bool(secret and header_value and hmac.compare_digest(header_value, f"Bearer {secret}"))


def _authorized(header_value: str, query_token: str) -> bool:
    if _bearer_ok(header_value, os.getenv("CRON_SECRET", "")):
        return True
    setup_token = os.getenv("SETUP_TOKEN", "")
    return bool(setup_token and query_token and hmac.compare_digest(query_token, setup_token))


def _base_url() -> str:
    return (os.getenv("VERCEL_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _env_report():
    return {name: bool((os.getenv(name) or "").strip()) for name in REQUIRED_ENV}


def _count_rows(table: str):
    try:
        from database.db import conn_ctx

        with conn_ctx() as conn:
            row = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()
        return int(row["n"]) if row is not None else 0
    except Exception as exc:  # pragma: no cover - diagnostics only
        return f"unavailable ({type(exc).__name__})"


def _pay_texts_probe():
    """Which Pay screens the crypto choice screen needs are actually translated."""
    try:
        import pay_bot

        keys = ("pick_method", "b_stars", "b_crypto", "crypto_bonus", "what_nc", "what_vip", "what_don")
        return {k: k in pay_bot.TX["ru"] for k in keys}
    except Exception as exc:  # pragma: no cover - diagnostics only
        return {"error": type(exc).__name__}


def _schema_report():
    """Schema actually in use plus per-schema table counts."""
    from database.db import conn_ctx

    with conn_ctx() as conn:
        row = conn.execute("SELECT current_schema() AS s").fetchone()
        current = row["s"] if row is not None else None
        rows = conn.execute(
            "SELECT table_schema, count(*) AS n FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') "
            "GROUP BY 1 ORDER BY 1"
        ).fetchall()
        per = {r["table_schema"]: int(r["n"]) for r in rows}
        names = [
            r["table_name"]
            for r in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = current_schema() ORDER BY table_name"
            ).fetchall()
        ]
    return {"current_schema": current, "per_schema": per, "tables": names}


def _table_count():
    """Number of tables in the application database."""
    from database.db import conn_ctx

    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM information_schema.tables "
            "WHERE table_schema = current_schema()"
        ).fetchone()
    if row is None:
        return 0
    try:
        return int(row["n"])
    except (TypeError, KeyError, IndexError):
        return int(row[0])


def _user_count():
    """Number of rows in ``users``; grows as soon as the bot handles /start."""
    try:
        from database.db import conn_ctx

        with conn_ctx() as conn:
            row = conn.execute("SELECT count(*) AS n FROM users").fetchone()
        if row is None:
            return 0
        try:
            return int(row["n"])
        except (TypeError, KeyError, IndexError):
            return int(row[0])
    except Exception as exc:  # pragma: no cover - diagnostics only
        return f"unavailable ({type(exc).__name__})"


async def _bot_identity(bot):
    try:
        me = await bot.get_me()
        return {"id": me.id, "username": me.username}
    except Exception as exc:  # pragma: no cover - diagnostics only
        return {"error": type(exc).__name__}


async def _webhook_info(bot):
    try:
        info = await bot.get_webhook_info()
    except Exception as exc:  # pragma: no cover - diagnostics only
        return {"error": type(exc).__name__}
    return {
        "url": info.url or "",
        "allowed_updates": info.allowed_updates,
        "max_connections": info.max_connections,
        "pending_update_count": info.pending_update_count,
        "last_error_message": info.last_error_message or "",
        "last_error_date": str(info.last_error_date or ""),
    }


async def _runtime_ready():
    from api.telegram import _main_runtime, _pay_runtime

    _STAGE["name"] = "main runtime"
    await _main_runtime()
    _STAGE["name"] = "pay runtime"
    await _pay_runtime()


async def _webhook_targets():
    """[(bot, bot_key, secret_env_name, dispatcher)] for primary, mirrors and Pay."""
    from loader import bot as primary_bot, dp, mirror_bots
    import pay_bot

    targets = [(primary_bot, str(primary_bot.id), "MAIN_WEBHOOK_SECRET", dp)]
    for mirror in mirror_bots:
        targets.append((mirror, str(mirror.id), "MAIN_WEBHOOK_SECRET", dp))
    targets.append((pay_bot.bot, "pay", "PAY_WEBHOOK_SECRET", pay_bot.dp))
    return targets


async def _run_job(job: str, mode: str = "set"):
    if job == "ping":
        _STAGE["name"] = "ping"
        return {"service": "nexora-main-pay", "env": _env_report(),
                "base_url": _base_url()}

    if job == "env":
        _STAGE["name"] = "env"
        return {"env": _env_report(),
                "optional": {"CRYPTO_PAY_TOKEN": bool((os.getenv("CRYPTO_PAY_TOKEN") or "").strip())}}

    if job == "db":
        _STAGE["name"] = "database"
        report = _schema_report()
        report["users"] = _user_count()
        return report

    if job == "db_after_runtime":
        await _runtime_ready()
        _STAGE["name"] = "database after runtime"
        report = _schema_report()
        report["users"] = _user_count()
        return report

    if job == "init":
        await _runtime_ready()
        _STAGE["name"] = "identity"
        from loader import bot as primary_bot
        import pay_bot

        return {
            "schema": "ready",
            "tables": _table_count(),
            "main_bot": await _bot_identity(primary_bot),
            "pay_bot": await _bot_identity(pay_bot.bot),
        }

    if job == "crypto":
        # Live check of the Crypto Pay app: identity, balances, and a throwaway
        # invoice that is created and deleted immediately.
        await _runtime_ready()
        _STAGE["name"] = "crypto pay"
        from services import crypto_pay

        me = await crypto_pay.call("getMe")
        balances = await crypto_pay.call("getBalance") or []
        invoice = await crypto_pay.call(
            "createInvoice",
            asset=crypto_pay.asset(),
            amount="1",
            description="NEXORA connectivity test",
            expires_in=60,
        )
        await crypto_pay.call("deleteInvoice", invoice_id=invoice["invoice_id"])
        return {
            "enabled": crypto_pay.enabled(),
            "asset": crypto_pay.asset(),
            "app": (me or {}).get("name"),
            "usd_per_star": crypto_pay.usd_per_star(),
            "bonus_pct": crypto_pay.bonus_pct(),
            "balances": [b.get("currency") for b in balances if b.get("currency")],
            "invoice_roundtrip": "ok",
            "nc_packages": _count_rows("nc_packages"),
            "donation_presets": _count_rows("donation_presets"),
            "pay_texts": _pay_texts_probe(),
        }

    if job == "mirrors":
        # Поднимает все зеркала: вебхуки, пул экземпляров, статусы.
        await _runtime_ready()
        _STAGE["name"] = "mirror sync"
        from database import partners
        from services import mirrors

        rows = partners.list_bots()
        before = [{"bot_id": r["bot_id"], "username": r.get("username"), "status": r["status"],
                   "has_token": bool((r.get("token") or "").strip())} for r in rows]
        result = await mirrors.sync(force=(mode == "force"))
        after = [{"bot_id": r["bot_id"], "username": r.get("username"), "status": r["status"]}
                 for r in partners.list_bots()]
        return {"host": mirrors.HOST, "before": before, "sync": result, "after": after}

    if job == "mirrortest":
        # Живая проверка зеркал: каждому отправляем синтетический /start от имени владельца.
        # Владелец увидит ответ своего зеркала в Telegram — это и есть доказательство, что оно работает.
        await _runtime_ready()
        _STAGE["name"] = "mirror dispatch"
        from api.telegram import _dispatch
        from database import partners

        out = []
        for row in partners.list_bots():
            bid, owner = int(row["bot_id"]), int(row["owner_id"])
            update = {
                "update_id": 910000000 + random.randint(1, 10 ** 6),
                "message": {
                    "message_id": 1,
                    "date": int(time.time()),
                    "chat": {"id": owner, "type": "private"},
                    "from": {"id": owner, "is_bot": False, "first_name": "Owner",
                             "language_code": "ru"},
                    "text": "/start",
                    "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
                },
            }
            try:
                result = await _dispatch(str(bid), update)
            except Exception as exc:
                result = f"{type(exc).__name__}: {exc}"
            out.append({"bot_id": bid, "username": row.get("username"),
                        "status": row["status"], "result": result})
        return {"mirrors": out}

    if job == "uitest":
        # Проверка переключателя панели: дважды /menu от имени владельца (спрятать → показать).
        await _runtime_ready()
        _STAGE["name"] = "panel toggle"
        from api.telegram import _dispatch
        from config import ADMIN_IDS
        from loader import bot as primary_bot

        if not ADMIN_IDS:
            return {"error": "ADMIN_IDS is empty"}
        chat_id = sorted(ADMIN_IDS)[0]
        out = []
        for run in (1, 2):
            update = {
                "update_id": 920000000 + random.randint(1, 10 ** 6),
                "message": {
                    "message_id": 1, "date": int(time.time()),
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": chat_id, "is_bot": False, "first_name": "Owner",
                             "language_code": "ru"},
                    "text": "/menu",
                    "entities": [{"type": "bot_command", "offset": 0, "length": 5}],
                },
            }
            try:
                result = await _dispatch(str(primary_bot.id), update)
            except Exception as exc:
                result = f"{type(exc).__name__}: {exc}"
            from handlers.start import _panel_hidden
            out.append({"run": run, "result": result,
                        "hidden_after": _panel_hidden(primary_bot.id, chat_id)})
        return {"owner": chat_id, "runs": out}

    if job == "godprobe":
        # Диагностика GOD PANEL: собираем экраны с заглушками, ловим падения.
        await _runtime_ready()
        _STAGE["name"] = "god panel probe"
        from types import SimpleNamespace
        from config import ADMIN_IDS

        if not ADMIN_IDS:
            return {"error": "ADMIN_IDS is empty"}
        uid = sorted(ADMIN_IDS)[0]

        class FakeMsg:
            def __init__(self):
                self.chat = SimpleNamespace(id=uid, type="private")
                self.message_id = 1

            async def edit_text(self, text, **kw):
                return SimpleNamespace(message_id=1)

            async def answer(self, text, **kw):
                return SimpleNamespace(message_id=2)

            async def answer_document(self, *a, **kw):
                return SimpleNamespace(message_id=3)

        class FakeCb:
            def __init__(self, data):
                self.id = "probe"
                self.data = data
                self.message = FakeMsg()
                self.from_user = SimpleNamespace(id=uid, is_bot=False, first_name="Owner",
                                                 username="owner", full_name="Owner",
                                                 language_code="ru")

            async def answer(self, *a, **kw):
                return True

        class FakeState:
            async def clear(self):
                return None

            async def set_state(self, *a, **kw):
                return None

            async def update_data(self, *a, **kw):
                return None

            async def get_data(self):
                return {}

        st = FakeState()
        out = {}
        checks = []

        import handlers.admin.tools_admin as TA
        import handlers.admin.broadcast_admin as BA
        import handlers.admin.settings as ST
        checks.append(("health", TA.health_cb, (FakeCb("god_health"),)))
        checks.append(("broadcast", BA.home, (FakeCb("god_bc"), st)))
        checks.append(("system", ST.system, (FakeCb("god_sys"), st)))
        for section in ("gifts", "streak"):
            checks.append((f"section_{section}",
                           (lambda sec: (lambda: ST.render_section(sec)))(section), ()))
        for name, fn, args in checks:
            try:
                res = await fn(*args)
                text = ""
                if isinstance(res, tuple):
                    text = str(res[0])[:120]
                out[name] = {"ok": True, "text": text}
            except Exception as exc:
                out[name] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        try:
            from handlers.admin.home import home_kb
            markup = home_kb(0)
            paint = [(b.text, getattr(b, "style", None)) for r in markup.inline_keyboard for b in r]
            out["home_kb"] = {"ok": True, "rows": len(markup.inline_keyboard),
                              "colored": [p for p in paint if p[1]],
                              "plain": sum(1 for p in paint if not p[1])}
        except Exception as exc:
            out["home_kb"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        try:
            from handlers.games import _home_kb as games_kb
            out["games_kb"] = [b.text for r in games_kb().inline_keyboard for b in r]
        except Exception as exc:
            out["games_kb"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        try:
            from database.db import get_user_title, set_user_title
            set_user_title(uid, "проверка")
            got = get_user_title(uid)
            set_user_title(uid, "")
            out["title"] = {"ok": got == "проверка", "value": got,
                            "cleared": get_user_title(uid) == ""}
        except Exception as exc:
            out["title"] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        return out

    if job == "usercard":
        # Админ-карточка пользователя: карточка, кнопки, платежи и крипта — только чтение.
        await _runtime_ready()
        _STAGE["name"] = "user card"
        from config import ADMIN_IDS
        from handlers.admin.users import card
        from database import paydb
        from database import streaks

        if not ADMIN_IDS:
            return {"error": "ADMIN_IDS is empty"}
        uid = sorted(ADMIN_IDS)[0]
        out = {"uid": uid}
        try:
            text, markup = card(uid)
            out["card_chars"] = len(text or "")
            out["buttons"] = [b.text for row in markup.inline_keyboard for b in row]
        except Exception as exc:
            out["card_error"] = f"{type(exc).__name__}: {exc}"
        try:
            out["streak"] = streaks.info(uid)
        except Exception as exc:
            out["streak_error"] = f"{type(exc).__name__}: {exc}"
        try:
            rows = paydb.list_payments(uid, limit=3)
            out["stars"] = [{"amount": r["amount"], "kind": r.get("kind"),
                             "status": r.get("status")} for r in rows]
        except Exception as exc:
            out["stars_error"] = f"{type(exc).__name__}: {exc}"
        try:
            from services import crypto_pay
            out["crypto"] = [{"usd": r.get("usd"), "status": r.get("status")}
                             for r in crypto_pay.user_invoices(uid, 3)]
        except Exception as exc:
            out["crypto_error"] = f"{type(exc).__name__}: {exc}"
        return out

    if job == "shop":
        # Проверка магазина без побочных эффектов: тарифы VIP, панель меню,
        # расчёт своей суммы NC и разбор payload новой покупки.
        await _runtime_ready()
        _STAGE["name"] = "shop probe"
        from database.db import get_setting
        from keyboards.user import main_keyboard
        from services import crypto_pay, plans
        import handlers.shop as shop_handlers
        import pay_bot

        out = {"tiers": [{"key": p["key"], "days": p["days"], "stars": p["stars"],
                          "usd": p.get("usd"), "life": bool(p.get("life"))}
                         for p in plans.plans()]}
        labels = [b.text for row in main_keyboard("ru", False).keyboard for b in row]
        out["panel_buttons"] = labels
        out["vip_in_panel"] = any("VIP" in x for x in labels)
        try:
            text, markup = shop_handlers.vip_view(1, "ru")
            buttons = [b.text for row in markup.inline_keyboard for b in row] if markup else []
            out["vip_page"] = {"ok": True, "chars": len(text), "buttons": buttons,
                               "has_lifetime": any("Навсегда" in b for b in buttons),
                               "usdt_rows": sum(1 for b in buttons if "USDT" in b)}
        except Exception as exc:
            out["vip_page"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            out["custom_666"] = {"nc": 666, "stars": shop_handlers.stars_for_nc(666),
                                 "usd": round(shop_handlers.usd_for_nc(666), 2),
                                 "rate": round(shop_handlers.nc_rate(), 3)}
        except Exception as exc:
            out["custom_666"] = {"error": f"{type(exc).__name__}: {exc}"}
        from config import ADMIN_IDS
        from handlers.common import role_badge
        staff = sorted(ADMIN_IDS)[0] if ADMIN_IDS else 1
        out["role_owner"] = role_badge(staff)
        balance, role = shop_handlers.money(staff, "ru")
        from services.i18n import t as _t
        out["shop_page_owner"] = _t("ru", "shop_page", balance=balance, role=role,
                                    balance_line=(role or f"🪙 Баланс: <b>{balance} NC</b>"), vip="—")
        try:
            out["panel_owner"] = [b.text for row in main_keyboard("ru", True).keyboard for b in row]
        except Exception as exc:
            out["panel_owner"] = f"{type(exc).__name__}: {exc}"
        out["gift_vip_hours"] = int(get_setting("nc_vip_bonus_hours") or 0)
        out["crypto_enabled"] = crypto_pay.enabled()
        out["payload_nc_custom"] = pay_bot.parse_payload("ncc:666:300")
        out["payload_lifetime"] = pay_bot.parse_payload("vip:%d:%d" % (
            plans.LIFETIME_DAYS, (plans.plans()[-1]["stars"])))
        return out

    if job == "selftest":
        # Feed a synthetic /start through the real dispatcher for the first
        # owner id: exercises secret check, FSM storage, handlers and DB writes,
        # and the bot answers the owner in Telegram.
        await _runtime_ready()
        _STAGE["name"] = "selftest dispatch"
        from config import ADMIN_IDS
        from loader import bot as primary_bot
        from api.telegram import _dispatch

        if not ADMIN_IDS:
            return {"error": "ADMIN_IDS is empty"}
        chat_id = sorted(ADMIN_IDS)[0]
        update = {
            "update_id": 900000000 + random.randint(1, 10 ** 6),
            "message": {
                "message_id": 1,
                "date": int(time.time()),
                "chat": {"id": chat_id, "type": "private"},
                "from": {
                    "id": chat_id,
                    "is_bot": False,
                    "first_name": "Owner",
                    "language_code": "ru",
                },
                "text": "/start",
                "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
            },
        }
        dispatched = await _dispatch(str(primary_bot.id), update)
        return {"dispatched": dispatched, "users": _user_count()}

    if job == "status":
        await _runtime_ready()
        _STAGE["name"] = "status"
        from loader import bot as primary_bot, mirror_bots
        import pay_bot

        return {
            "schema": _schema_report(),
            "users": _user_count(),
            "main_bot": await _bot_identity(primary_bot),
            "pay_bot": await _bot_identity(pay_bot.bot),
            "main_webhook": await _webhook_info(primary_bot),
            "pay_webhook": await _webhook_info(pay_bot.bot),
            "mirror_count": len(mirror_bots),
        }

    if job == "webhooks":
        await _runtime_ready()
        _STAGE["name"] = "webhooks"
        targets = await _webhook_targets()
        base = _base_url()
        registered = {}
        try:
            for bot, key, secret_name, dispatcher in targets:
                if mode == "delete":
                    await bot.delete_webhook(drop_pending_updates=False)
                    registered[key] = "deleted"
                    continue
                secret = os.getenv(secret_name, "")
                if not secret:
                    registered[key] = f"missing {secret_name}"
                    continue
                url = f"{base}/api/telegram?{urlencode({'bot': key})}"
                await bot.set_webhook(
                    url=url,
                    secret_token=secret,
                    allowed_updates=dispatcher.resolve_used_update_types(),
                    drop_pending_updates=False,
                )
                registered[key] = "registered"
        finally:
            if mode != "delete":
                for bot, *_ in targets:
                    await bot.session.close()
        return {"mode": mode, "targets": registered}

    if job in ("", "auto"):
        await _runtime_ready()
        _STAGE["name"] = "scheduler"
        from services.scheduler import run_serverless_once

        await run_serverless_once()
        _STAGE["name"] = "pay maintenance"
        import pay_bot

        return {"main": "ok", "pay": await pay_bot.maintenance_once()}

    raise ValueError("unknown job")


class handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Never write query strings (they may carry the setup token) to the logs.
        print("[NEXORA cron] " + (fmt % args).split("?")[0])

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        query = parse_qs(urlparse(self.path).query)
        token = (query.get("token") or [""])[0]
        if not _authorized(self.headers.get("Authorization", ""), token):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        job = (query.get("job") or [""])[0]
        mode = (query.get("mode") or ["set"])[0]
        _STAGE["name"] = "bootstrap"
        try:
            from api.telegram import _run

            result = _run(_run_job(job, mode), timeout=55)
        except ValueError:
            return self._send(200, {"ok": False, "error": "unknown job"})
        except Exception as exc:
            print(f"[NEXORA cron] job {job!r} failed at stage {_STAGE['name']!r}: "
                  f"{type(exc).__name__}")
            traceback.print_exc(limit=3)
            payload = {
                "ok": False,
                "job": job,
                "stage": _STAGE["name"],
                "type": type(exc).__name__,
            }
            missing = getattr(exc, "name", None)
            if missing:
                payload["module"] = missing
            frames = traceback.extract_tb(exc.__traceback__)
            if frames:
                last = frames[-1]
                payload["where"] = f"{last.filename.rsplit('/', 1)[-1]}:{last.lineno}"
            return self._send(200, payload)
        return self._send(200, {"ok": True, "job": job, "result": result})
