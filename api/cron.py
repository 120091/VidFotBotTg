"""Authenticated one-shot maintenance endpoint for Vercel Cron Jobs."""
from __future__ import annotations

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _authorized(value: str) -> bool:
    expected = os.getenv("CRON_SECRET", "")
    return bool(expected and value and hmac.compare_digest(value, f"Bearer {expected}"))


async def _run_job(job: str):
    from api.telegram import _main_runtime, _pay_runtime
    if job == "main":
        await _main_runtime()
        from services.scheduler import run_serverless_once
        await run_serverless_once()
        return {"main": "ok"}
    if job == "pay":
        await _pay_runtime()
        import pay_bot
        return {"pay": await pay_bot.maintenance_once()}
    raise ValueError("unknown job")


class handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[NEXORA cron] " + (fmt % args).split("?")[0])

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not _authorized(self.headers.get("Authorization", "")):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        job = (parse_qs(urlparse(self.path).query).get("job") or [""])[0]
        try:
            from api.telegram import _run
            result = _run(_run_job(job), timeout=55)
        except ValueError:
            return self._send(404, {"ok": False, "error": "unknown job"})
        except Exception as exc:
            print(f"[NEXORA cron] job failed: {type(exc).__name__}")
            return self._send(500, {"ok": False, "error": "maintenance failed"})
        return self._send(200, {"ok": True, "result": result})
