"""Vercel-compatible Telegram webhook entry point for NEXORA main and Pay bots.

The process-local event loop keeps aiogram/aiohttp sessions on one loop across
warm invocations. Durable state lives in PostgreSQL; no background worker is
started in this function.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_LOOP = None
_LOOP_THREAD = None
_LOOP_INIT_LOCK = threading.Lock()
_MAIN_READY = False
_PAY_READY = False
_MAIN_INIT_LOCK = None
_PAY_INIT_LOCK = None
_MAX_BODY = 2 * 1024 * 1024


def _get_event_loop():
    global _LOOP, _LOOP_THREAD
    with _LOOP_INIT_LOCK:
        if _LOOP is not None and _LOOP.is_running():
            return _LOOP
        ready = threading.Event()

        def run_loop():
            global _LOOP
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _LOOP = loop
            ready.set()
            loop.run_forever()

        _LOOP_THREAD = threading.Thread(target=run_loop, name="nexora-asyncio", daemon=True)
        _LOOP_THREAD.start()
        if not ready.wait(5):
            raise RuntimeError("Async event loop did not start")
        return _LOOP


def _run(coro, timeout=55):
    loop = _get_event_loop()
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result(timeout=timeout)


def _secret_name(bot_key: str) -> str | None:
    if bot_key == "pay":
        return "PAY_WEBHOOK_SECRET"
    if bot_key.isdigit():
        return "MAIN_WEBHOOK_SECRET"
    return None


def _authorized(bot_key: str, provided: str) -> bool:
    name = _secret_name(bot_key)
    expected = os.getenv(name, "") if name else ""
    return bool(expected and provided and hmac.compare_digest(provided, expected))


async def _main_runtime():
    global _MAIN_READY, _MAIN_INIT_LOCK
    if _MAIN_READY:
        return
    if _MAIN_INIT_LOCK is None:
        _MAIN_INIT_LOCK = asyncio.Lock()
    async with _MAIN_INIT_LOCK:
        if _MAIN_READY:
            return
        import config
        if not config.NEXORA_DATABASE_URL:
            raise RuntimeError("NEXORA_DATABASE_URL must point to managed PostgreSQL on Vercel")

        from database.db import init_db
        from database.paydb import init_pay_db
        from database.webhooks import ensure_schema
        init_db()
        init_pay_db()
        ensure_schema()

        from loader import bot, dp
        from handlers import ALL_ROUTERS
        from handlers.middleware import UserContext
        dp.message.outer_middleware(UserContext())
        dp.callback_query.outer_middleware(UserContext())
        from services.ui import EditSlotMiddleware
        dp.callback_query.outer_middleware(EditSlotMiddleware())
        for router in ALL_ROUTERS:
            dp.include_router(router)
        from services import texts
        texts.load()
        try:                       # поднимаем зеркала: вебхуки, пул, оформление
            from services import mirrors
            await mirrors.sync()
        except Exception as exc:
            print(f"[NEXORA webhook] mirror sync failed: {type(exc).__name__}")
        try:
            from services import emoji, commands
            emoji.load_from_db()
            await commands.setup(bot)
        except Exception as exc:
            print(f"[NEXORA webhook] optional main-bot startup task failed: {type(exc).__name__}")
        _MAIN_READY = True


async def _pay_runtime():
    global _PAY_READY, _PAY_INIT_LOCK
    if _PAY_READY:
        return
    if _PAY_INIT_LOCK is None:
        _PAY_INIT_LOCK = asyncio.Lock()
    async with _PAY_INIT_LOCK:
        if _PAY_READY:
            return
        await _main_runtime()
        import config
        if not config.PAY_BOT_TOKEN:
            raise RuntimeError("PAY_BOT_TOKEN is not configured")
        from database import pay_apps, paydb
        from services import crypto_pay
        paydb.init_pay_db()
        pay_apps.ensure_schema()
        crypto_pay.ensure_schema()
        try:
            crypto_pay.autoconfigure()
        except Exception as exc:
            print(f"[NEXORA webhook] crypto autoconfigure failed: {type(exc).__name__}")
        _PAY_READY = True


async def _dispatch(bot_key: str, update: dict):
    from database.webhooks import claim, finish
    if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
        raise ValueError("Malformed Telegram update")

    if bot_key == "pay":
        await _pay_runtime()
        import pay_bot
        bot, dp = pay_bot.bot, pay_bot.dp
        bot_id = bot.id
        secret = os.getenv("PAY_WEBHOOK_SECRET", "")
    else:
        await _main_runtime()
        from loader import bot as primary_bot, dp, mirror_bots
        bot_key = str(bot_key)
        available = {str(primary_bot.id): primary_bot}
        available.update({str(candidate.id): candidate for candidate in mirror_bots})
        bot = available.get(bot_key)
        if bot is None:
            # зеркало, созданное после старта процесса: поднимаем прямо из базы
            try:
                from services import mirrors
                bot = mirrors.instance(int(bot_key))
                if bot is not None:
                    await mirrors.connect(int(bot_key), activate=True)
            except Exception as exc:
                print(f"[NEXORA webhook] lazy mirror {bot_key}: {type(exc).__name__}")
                bot = None
        if bot is None:
            raise LookupError("Unknown main-bot instance")
        bot_id = bot.id
        secret = os.getenv("MAIN_WEBHOOK_SECRET", "")

    if not secret:
        raise RuntimeError("Webhook secret is not configured")
    status = claim(bot_id, update["update_id"])
    if status == "done":
        return "duplicate"
    if status == "busy":
        raise TimeoutError("A duplicate update is currently being processed")
    try:
        await dp.feed_raw_update(bot, update)
    except BaseException:
        finish(bot_id, update["update_id"], success=False)
        raise
    finish(bot_id, update["update_id"], success=True)
    return "processed"


class handler(BaseHTTPRequestHandler):
    """Vercel Python Function handler. URL query `bot=pay|<main bot id>`."""

    def log_message(self, fmt, *args):
        # Avoid writing request bodies, Telegram IDs, webhook secrets, or query strings.
        print("[NEXORA webhook] " + (fmt % args).split("?")[0])

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200, {"ok": True, "service": "NEXORA Telegram webhook"})

    def do_POST(self):
        query = parse_qs(urlparse(self.path).query)
        bot_key = (query.get("bot") or [""])[0]
        if bot_key != "pay" and not bot_key.isdigit():
            return self._send(404, {"ok": False, "error": "unknown bot route"})
        provided = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not _authorized(bot_key, provided):
            return self._send(401, {"ok": False, "error": "unauthorized"})

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send(400, {"ok": False, "error": "invalid content length"})
        if content_length <= 0 or content_length > _MAX_BODY:
            return self._send(413, {"ok": False, "error": "invalid request size"})
        try:
            payload = json.loads(self.rfile.read(content_length))
            result = _run(_dispatch(bot_key, payload))
        except LookupError:
            return self._send(404, {"ok": False, "error": "unknown bot instance"})
        except TimeoutError:
            return self._send(503, {"ok": False, "error": "duplicate update still processing"})
        except (ValueError, json.JSONDecodeError):
            return self._send(400, {"ok": False, "error": "invalid update"})
        except Exception as exc:
            # Do not leak exception text: it can contain Telegram API or database details.
            print(f"[NEXORA webhook] processing failed: {type(exc).__name__}")
            return self._send(500, {"ok": False, "error": "processing failed"})
        return self._send(200, {"ok": True, "result": result})
