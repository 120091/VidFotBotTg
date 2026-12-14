"""Мини-клиент Nexora Pay для ЛЮБОГО вашего бота (скопируйте файл в проект бота).

1) В Nexora Pay (владелец): /newapp mybot "Мой бот" https://ваш.домен/pay-webhook
   → бот пришлёт секрет (хранить только в .env!).  /additem mybot vip30 150 "VIP 30 дней"
2) Кнопка оплаты в вашем боте:  url = pay_link("PayNexora_bot", "mybot", "vip30")
3) Приём уведомления об оплате (aiohttp):

    from aiohttp import web
    async def hook(request):
        body = await request.read()
        if not verify(SECRET, body, request.headers.get("X-Nexora-Signature", "")):
            return web.Response(status=403)
        data = json.loads(body)      # event: payment | refund, user_id, item, stars, charge_id
        if data["event"] == "payment":
            ...  # выдать товар (повторы возможны — проверяйте charge_id!)
        return web.Response(text="ok")
"""
import hashlib
import hmac


def pay_link(pay_bot_username, app_key, item_id):
    return f"https://t.me/{pay_bot_username.lstrip('@')}?start=app_{app_key}_{item_id}"


def verify(secret, body: bytes, signature: str) -> bool:
    good = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, signature or "")
