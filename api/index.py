"""Supported Python entrypoint for Vercel; dispatches the webhook and cron routes."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from api.cron import handler as CronHandler
from api.telegram import handler as TelegramHandler


class handler(BaseHTTPRequestHandler):
    # Reuse the tested response methods from the individual route handlers.
    _send = TelegramHandler._send

    def log_message(self, fmt, *args):
        print("[NEXORA Vercel] " + (fmt % args).split("?")[0])

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/")
        query = parse_qs(urlparse(self.path).query)
        # Vercel Cron calls the cron path and marks the request with this header;
        # the path itself arrives rewritten, so the marker is the reliable signal.
        if self.headers.get("x-vercel-cron") or path.endswith("/cron") or "job" in query:
            return CronHandler.do_GET(self)
        return TelegramHandler.do_GET(self)

    def do_POST(self):
        return TelegramHandler.do_POST(self)
