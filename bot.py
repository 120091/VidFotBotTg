"""Запуск NEXORA: основной бот + зеркала в одном процессе."""
import asyncio
import traceback

from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError

from loader import bot, dp, mirror_bots
from database.db import init_db
from database.paydb import init_pay_db
from handlers import ALL_ROUTERS
from handlers.middleware import UserContext
from services.scheduler import check_instances, run_scheduler


async def warm_up(b, name):
    """Ждёт связи с Telegram: при плохой сети/VPN первые соединения могут сбрасываться."""
    attempt = 0
    while True:
        attempt += 1
        try:
            await b.get_me()
            return True
        except TelegramUnauthorizedError:
            print(f"[{name}] Токен отклонён Telegram — проверь BOT_TOKEN в .env")
            return False
        except Exception as e:
            print(f"[{name}] Нет связи с Telegram (попытка {attempt}): {type(e).__name__}. Повтор через 5 с…")
            await asyncio.sleep(5)


async def main():
    init_db()
    from services import texts as _texts
    _texts.load()          # правки текстов из админки
    init_pay_db()

    mw = UserContext()
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    from services.ui import EditSlotMiddleware
    dp.callback_query.outer_middleware(EditSlotMiddleware())
    for router in ALL_ROUTERS:
        dp.include_router(router)

    bots = [bot, *mirror_bots]
    ready = []
    for i, b in enumerate(bots):
        if await warm_up(b, "основной" if i == 0 else f"зеркало {i}"):
            ready.append(b)
    if not ready:
        return
    await check_instances()
    for b in ready:
        for _ in range(5):
            try:
                await b.delete_webhook(drop_pending_updates=False)
                break
            except Exception:
                await asyncio.sleep(3)

    from services import emoji, commands
    try:
        emoji.load_from_db()
        await emoji.refresh(ready[0])
        print(f"[NEXORA] анимированных эмодзи подключено: {len(emoji.MAP)}")
    except Exception as e:
        print(f"[NEXORA] эмодзи: {e}")
    for b in ready:
        try:
            await commands.setup(b)
        except Exception as e:
            print(f"[NEXORA] меню команд: {e}")
    sched = asyncio.create_task(run_scheduler())
    from services import partner_runner
    partner_task = asyncio.create_task(partner_runner.run(dp))
    print(f"Nexora запущен! Экземпляров: {len(ready)}")
    try:
        while True:       # при разрыве сети перезапускаем опрос, а не падаем
            try:
                await dp.start_polling(*ready, allowed_updates=dp.resolve_used_update_types(),
                                       handle_signals=False)
                break
            except TelegramNetworkError as e:
                print(f"Сеть оборвалась ({type(e).__name__}). Переподключение через 5 с…")
                await asyncio.sleep(5)
            except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
                raise
            except Exception:
                traceback.print_exc()
                await asyncio.sleep(5)
    finally:
        sched.cancel()
        partner_task.cancel()
        for b in ready:
            await b.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Nexora остановлен.")
