"""Фоновые задачи: VIP за топ, возвраты зависших просмотров,
проверка экземпляров ботов (heartbeat), автобэкап."""
import asyncio
import traceback

from database import db
from database.content import refund_stale_views
from database.social import heartbeat, process_top_vip, upsert_instance
from services import botpool

HEARTBEAT_SEC = 60


async def check_instances():
    for bot in botpool.all_bots():
        try:
            me = await asyncio.wait_for(bot.get_me(), 15)
            ok, err = True, ""
            upsert_instance(bot.id, me.username,
                            "primary" if bot.id == botpool.PRIMARY_ID else "mirror")
        except Exception as e:
            ok, err = False, f"{type(e).__name__}: {e}"
        old, new = heartbeat(bot.id, ok, err)
        if old and old != new:
            with db.conn_ctx() as c:
                row = c.execute("SELECT username FROM bot_instances WHERE bot_id = ?",
                                (bot.id,)).fetchone()
            name = "@" + (row["username"] if row and row["username"] else str(bot.id))
            await botpool.notify_admins(
                f"⚠️ Бот {name} недоступен.\n{err[:200]}" if new == "offline"
                else f"✅ Бот {name} снова в сети.", parse_mode=None)


async def award_top_vip():
    winners = process_top_vip()
    for w in winners:
        await botpool.notify_user(
            w["user_id"],
            f"🏆 Ты в топе {'зрителей' if w.get('kind') == 'activity' else 'авторов'}! VIP бесплатно на {w['days']} дн. "
            f"(до {w['until']:%d.%m.%Y}). Место: {w['rank']}.")
    return winners


async def _backup_to_group(files):
    """Полная копия БД уходит только владельцам в личку (в ней пользователи и токены —
    в группу модерации её отправлять нельзя). Память библиотеки — отдельно, services/memory."""
    try:
        bot = botpool.primary()
        if not (bot and int(db.get_setting("backup_to_group") or 0)):
            return
        from aiogram.types import FSInputFile
        from config import OWNER_IDS
        for f in files:
            if f.stem.startswith(db.DB_NAME.stem) and "pay" not in f.stem:
                for owner in sorted(OWNER_IDS):
                    try:
                        await bot.send_document(
                            owner, FSInputFile(f), disable_notification=True,
                            caption=f"💾 Автокопия базы NEXORA · {db.now_str()} UTC\n"
                                    "Положи файл в папку проекта вместо nexora.db (бот выключен).")
                    except Exception:
                        pass
    except Exception as error:
        print(f"[NEXORA] backup→owners: {error}")


async def modsync_tick():
    try:
        bot = botpool.primary()
        if bot:
            from services import moderation
            await moderation.resync_dirty(bot)
    except Exception as error:
        print(f"[NEXORA] modsync: {error}")


async def partner_income_tick():
    """Начисляет владельцам зеркал NC за вчерашнюю активность (идемпотентно)."""
    try:
        from datetime import datetime, timedelta
        from database import partners
        day = (datetime.utcnow() - timedelta(days=1)).strftime("%Y-%m-%d")
        n = partners.pay_active_daily(day)
        if n:
            print(f"[NEXORA] зеркала: начислено за активность — {n} NC")
    except Exception as error:
        print(f"[NEXORA] partner income: {error}")


async def games_tick():
    try:
        from database import games
        n = games.recover_stale(10)
        if n:
            print(f"[NEXORA] игры: закрыто зависших раундов — {n}")
    except Exception as error:
        print(f"[NEXORA] games: {error}")


async def memory_tick():
    try:
        chat = int(db.get_setting("mod_chat_id") or 0)
        bot = botpool.primary()
        if chat and bot:
            from services import memory
            await memory.save(bot, chat)
    except Exception as error:
        print(f"[NEXORA] memory: {error}")


async def autobackup():
    # PostgreSQL backups must be managed by the database provider; Vercel's
    # ephemeral filesystem is not a safe destination for local backup files.
    if db.is_remote(db.NEXORA_DATABASE_URL) or db.is_remote(db.PAY_DATABASE_URL):
        return
    hours = int(db.get_setting("autobackup_hours"))
    if hours <= 0:
        return
    with db.conn_ctx() as c:
        row = c.execute("SELECT value FROM schema_info WHERE key = 'last_autobackup'").fetchone()
    last = db.parse_dt(row["value"]) if row else None
    if last and (db.utcnow() - last).total_seconds() < hours * 3600:
        return
    files = db.backup_all("auto")
    await _backup_to_group(files)
    db.prune_backups(int(db.get_setting("autobackup_keep")))
    with db.conn_ctx() as c:
        c.execute("INSERT INTO schema_info (key, value) VALUES ('last_autobackup', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                  (db.now_str(),))


async def run_serverless_once():
    """Run one bounded-ish scheduler pass; suitable for an authenticated cron call."""
    await check_instances()
    await award_top_vip()
    await modsync_tick()
    await games_tick()
    refund_stale_views(10)
    await partner_income_tick()
    from services import autopost as _ap
    await _ap.daily_summary()


async def run_scheduler():
    tick = 0
    while True:
        try:
            if tick % HEARTBEAT_SEC == 0:
                await check_instances()
            await award_top_vip()
            from services import autopost as _ap
            await _ap.tick()
            if tick % 300 == 0:
                await _ap.daily_summary()
            if tick % 120 == 0:
                await memory_tick()
                await modsync_tick()
                await games_tick()
            if tick % 60 == 0:
                refund_stale_views(10)
                await partner_income_tick()
                await autobackup()
        except asyncio.CancelledError:
            raise
        except Exception:
            traceback.print_exc()
        tick += 30
        await asyncio.sleep(30)
