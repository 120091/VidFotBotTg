"""Authenticated maintenance / setup endpoint for Vercel.

Authorised either by the ``Authorization: Bearer $CRON_SECRET`` header that
Vercel Cron Jobs send automatically, or by a short-lived ``SETUP_TOKEN`` passed
as the ``token`` query parameter (used only for one-off provisioning from a
browser, and removed from the project once setup is finished).

Jobs
----
``job`` (query parameter, optional)
    ``auto`` (default) — periodic maintenance: scheduler tick + Pay maintenance.
    ``init``           — build the runtime and create the database schema.
    ``status``         — read-only: report DB table count and Telegram webhook
                         state for the main and Pay bots.
    ``webhooks``       — register Telegram webhooks (``mode=set``, default) or
                         remove them (``mode=delete``) for rollback.
"""
from __future__ import annotations

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE_URL = "https://nexora-main-pay.vercel.app"


def _bearer_ok(header_value: str, secret: str) -> bool:
    return bool(secret and header_value and hmac.compare_digest(header_value, f"Bearer {secret}"))


def _authorized(header_value: str, query_token: str) -> bool:
    if _bearer_ok(header_value, os.getenv("CRON_SECRET", "")):
        return True
    setup_token = os.getenv("SETUP_TOKEN", "")
    return bool(setup_token and query_token and hmac.compare_digest(query_token, setup_token))


def _base_url() -> str:
    return (os.getenv("VERCEL_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _table_count():
    """Number of tables in the application database (None when unsupported)."""
    try:
        from database.db import conn_ctx

        with conn_ctx() as conn:
            row = conn.execute(
                "SELECT count(*) AS n FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            ).fetchone()
        if row is None:
            return None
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
        "pending_update_count": info.pending_update_count,
        "last_error_message": info.last_error_message or "",
        "last_error_date": str(info.last_error_date or ""),
    }


async def _webhook_targets():
    """[(bot, bot_key, secret_env)] for the primary bot, mirrors and Pay."""
    from loader import bot as primary_bot, dp, mirror_bots
    import pay_bot

    await _runtime_ready()
    targets = [(primary_bot, str(primary_bot.id), "MAIN_WEBHOOK_SECRET", dp)]
    for mirror in mirror_bots:
        targets.append((mirror, str(mirror.id), "MAIN_WEBHOOK_SECRET", dp))
    targets.append((pay_bot.bot, "pay", "PAY_WEBHOOK_SECRET", pay_bot.dp))
    return targets


async def _runtime_ready():
    from api.telegram import _main_runtime, _pay_runtime

    await _main_runtime()
    await _pay_runtime()


async def _run_job(job: str, mode: str = "set"):
    if job in ("", "auto"):
        await _runtime_ready()
        from services.scheduler import run_serverless_once

        await run_serverless_once()
        import pay_bot

        return {"main": "ok", "pay": await pay_bot.maintenance_once()}

    if job == "init":
        await _runtime_ready()
        from loader import bot as primary_bot

        import pay_bot

        return {
            "schema": "ready",
            "tables": _table_count(),
            "main_bot": await _bot_identity(primary_bot),
            "pay_bot": await _bot_identity(pay_bot.bot),
        }

    if job == "status":
        await _runtime_ready()
        from loader import bot as primary_bot, mirror_bots

        import pay_bot

        result = {
            "tables": _table_count(),
            "main_bot": await _bot_identity(primary_bot),
            "pay_bot": await _bot_identity(pay_bot.bot),
            "main_webhook": await _webhook_info(primary_bot),
            "pay_webhook": await _webhook_info(pay_bot.bot),
            "mirror_count": len(mirror_bots),
        }
        return result

    if job == "webhooks":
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
        try:
            from api.telegram import _run

            result = _run(_run_job(job, mode), timeout=55)
        except ValueError:
            return self._send(404, {"ok": False, "error": "unknown job"})
        except Exception as exc:
            print(f"[NEXORA cron] job failed: {type(exc).__name__}")
            return self._send(500, {"ok": False, "error": "maintenance failed",
                                    "type": type(exc).__name__})
        return self._send(200, {"ok": True, "result": result})
