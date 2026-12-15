"""Зеркала на Vercel: у каждого свой вебхук, свой экземпляр Bot и общий код.

Почему так: на Vercel нет фонового процесса, поэтому long-polling из
`services.partner_runner` там не живёт. Рабочая схема — как у основного бота:
Telegram присылает апдейты зеркала на `/api/telegram?bot=<id>`, а мы поднимаем
экземпляр `Bot` из токена, который лежит в базе (`partner_bots.token`).

Главное правило: код у всех один (этот же репозиторий). Поэтому, как только мы
выпускаем обновление и Vercel пересобирает проект, все зеркала автоматически
начинают работать на новой версии — отдельно обновлять их не нужно.
"""
import os

from database import partners
from database.db import get_setting, set_setting
from services import botpool

HOST = (os.getenv("NEXORA_PUBLIC_URL")
        or os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
        or "nexora-main-pay.vercel.app").strip().rstrip("/")
if not HOST.startswith("http"):
    HOST = "https://" + HOST

WH_KEY = "mirror_webhook_{}"      # в настройках: какой URL вебхука уже стоит у зеркала


def webhook_url(bot_id):
    return f"{HOST}/api/telegram?bot={int(bot_id)}"


def _secret():
    return os.getenv("MAIN_WEBHOOK_SECRET", "")


def enabled():
    """Зеркала вообще включены в панели?"""
    try:
        return bool(int(get_setting("feat_partners") or 0))
    except (TypeError, ValueError):
        return False


def instance(bot_id):
    """Экземпляр Bot зеркала. Создаёт и регистрирует в пуле, если ещё нет."""
    import loader
    bid = int(bot_id)
    bot = botpool.POOL.get(bid)
    if bot is not None:
        return bot
    row = partners.get_bot(bid) or {}
    token = (row.get("token") or "").strip()
    if not token:
        return None
    try:
        bot = botpool.make_bot(token)
    except Exception:
        return None
    botpool.register(bot)
    if all(getattr(b, "id", None) != bid for b in loader.mirror_bots):
        loader.mirror_bots.append(bot)
    return bot


async def _decorate(bot):
    """Оформляет зеркало как копию основного: описание, короткое описание, команды."""
    try:
        main = botpool.primary()
        if main is not None and main.id != bot.id:
            desc = getattr(await main.get_my_description(), "description", None)
            short = getattr(await main.get_my_short_description(), "short_description", None)
            if desc:
                await bot.set_my_description(desc)
            if short:
                await bot.set_my_short_description(short)
        from services import commands
        await commands.setup(bot, admins=False)
    except Exception as exc:
        print(f"[NEXORA] оформление зеркала {getattr(bot, 'id', '?')}: {type(exc).__name__}")


async def connect(bot_id, *, activate=True, force=False):
    """Поднимает зеркало: проверяет токен, ставит вебхук, включает и оформляет.

    Возвращает (ok, причина). Безопасно вызывать повторно.
    """
    bid = int(bot_id)
    row = partners.get_bot(bid)
    if not row or row.get("status") == "deleted":
        return False, "зеркало удалено"
    bot = instance(bid)
    if bot is None:
        partners.set_status(bid, "error", "нет токена")
        return False, "нет токена"
    secret = _secret()
    if not secret:
        return False, "не задан MAIN_WEBHOOK_SECRET"
    try:
        me = await bot.get_me()
    except Exception as exc:
        partners.set_status(bid, "error", f"токен отклонён: {type(exc).__name__}")
        return False, "Telegram отклонил токен — создай зеркало заново"
    if (me.username or "") != (row.get("username") or ""):
        try:
            partners.set_username(bid, me.username)
        except Exception:
            pass
    url = webhook_url(bid)
    already = (get_setting(WH_KEY.format(bid)) or "") == url
    # Оформление (команды, кнопка меню, описание) обновляем при каждой новой версии кода:
    # так все зеркала сами подхватывают оформление основного бота.
    from services.version import VERSION
    ui_key = f"mirror_ui_{bid}"
    restyle = force or (get_setting(ui_key) or "") != VERSION
    if force or not already:
        try:
            await bot.set_webhook(url=url, secret_token=secret, drop_pending_updates=False)
        except Exception as exc:
            partners.set_status(bid, "error", f"setWebhook: {type(exc).__name__}")
            return False, f"не удалось поставить вебхук ({type(exc).__name__})"
        set_setting(WH_KEY.format(bid), url)
    if restyle:
        await _decorate(bot)
        set_setting(ui_key, VERSION)
    if activate and row.get("status") in ("pending", "error", "paused"):
        from services import partner_runner
        if row.get("status") == "pending":
            try:
                await partner_runner.activate(bid)          # pending → active + убирает «Загрузку»
            except Exception as exc:
                print(f"[NEXORA] зеркало {bid}: активация: {type(exc).__name__}")
        if (partners.get_bot(bid) or {}).get("status") != "active":
            partners.set_status(bid, "active", "")
    return True, "ok"


async def sync(force=False):
    """Приводит в порядок все зеркала: вебхуки, пул, статусы. Для cron и прогрева."""
    out = {"total": 0, "ok": 0, "failed": 0, "items": []}
    if not enabled():
        out["skipped"] = "feat_partners выключены"
        return out
    for row in partners.list_bots():
        bid = int(row["bot_id"])
        if row.get("status") == "deleted" or not (row.get("token") or "").strip():
            continue
        out["total"] += 1
        try:
            ok, why = await connect(bid, activate=True, force=force)
        except Exception as exc:
            ok, why = False, f"{type(exc).__name__}: {exc}"
        out["ok" if ok else "failed"] += 1
        if not ok:
            out["items"].append({"bot_id": bid, "error": why})
    return out


async def drop(bot_id):
    """Отключает зеркало: снимает вебхук и выкидывает из пула."""
    import loader
    bid = int(bot_id)
    bot = botpool.POOL.get(bid)
    if bot is not None:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
        except Exception:
            pass
        botpool.POOL.pop(bid, None)
        loader.mirror_bots[:] = [b for b in loader.mirror_bots if getattr(b, "id", None) != bid]
    try:
        set_setting(WH_KEY.format(bid), "")
    except Exception:
        pass
    return True
