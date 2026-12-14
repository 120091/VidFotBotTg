"""Register Telegram webhooks for the primary bot, configured mirrors, and Pay.

Run only after deploying the Vercel function and stopping all old polling
processes. Secrets are read from the environment and never printed.
"""
import argparse
import asyncio
import os
import re
from urllib.parse import urlencode, urlsplit

from config import BOT_TOKEN, MIRROR_BOT_TOKENS, PAY_BOT_TOKEN

_SECRET = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def _validate_url(value):
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or parts.query or parts.fragment:
        raise SystemExit("Base URL must be an HTTPS origin or URL path, without query/fragment")
    return value.rstrip("/")


def _validate_secret(name):
    value = os.getenv(name, "")
    if not _SECRET.fullmatch(value):
        raise SystemExit(f"{name} must be 1–256 characters: letters, numbers, underscore or hyphen")
    return value


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("VERCEL_BASE_URL", ""),
                        help="Deployment URL, e.g. https://project.vercel.app")
    args = parser.parse_args()
    base_url = _validate_url(args.base_url)
    main_secret = _validate_secret("MAIN_WEBHOOK_SECRET")
    pay_secret = _validate_secret("PAY_WEBHOOK_SECRET")
    if not BOT_TOKEN or not PAY_BOT_TOKEN:
        raise SystemExit("Both BOT_TOKEN and PAY_BOT_TOKEN must be configured")

    from loader import bot, dp, mirror_bots
    from handlers import ALL_ROUTERS
    for router in ALL_ROUTERS:
        dp.include_router(router)
    main_updates = dp.resolve_used_update_types()

    import pay_bot
    pay_updates = pay_bot.dp.resolve_used_update_types()

    targets = [(bot, str(bot.id), main_secret, main_updates)]
    targets.extend((mirror, str(mirror.id), main_secret, main_updates) for mirror in mirror_bots)
    targets.append((pay_bot.bot, "pay", pay_secret, pay_updates))

    try:
        for target, key, secret, updates in targets:
            url = f"{base_url}/api/telegram?{urlencode({'bot': key})}"
            await target.set_webhook(
                url=url,
                secret_token=secret,
                allowed_updates=updates,
                drop_pending_updates=False,
            )
            print(f"Webhook registered: {key}")
    finally:
        for target, *_ in targets:
            await target.session.close()
        if pay_bot.main_bot:
            await pay_bot.main_bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
