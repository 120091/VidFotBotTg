"""Контекст пользователя: язык, блокировка, обслуживание экземпляра."""
from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS, OWNER_IDS
from database.db import create_user, get_setting, get_user, guess_lang, is_user_blocked, touch_user
from database.social import approved_mirrors
from keyboards.user import main_keyboard
from services import botpool
from services.i18n import t, variants

from services.features import MENU_FEATURE, is_on

MENU_KEYS = tuple(MENU_FEATURE) + ("btn_admin",)
MENU_TEXTS = set().union(*(variants(k) for k in MENU_KEYS))
MENU_TEXTS |= set(variants("btn_hide_panel")) | set(variants("btn_show_panel"))
TEXT_FEATURE = {txt: feat for key, feat in MENU_FEATURE.items() for txt in variants(key)}
# callback_data (префикс) -> функция, которую можно отключить в панели
CALLBACK_FEATURE = {"p_mirrors": "mirrors", "mirror_submit": "mirrors", "p_lang": "lang",
                    "p_promo": "promo", "fav": "favs", "gift": "transfer", "p_gift": "transfer", "p_notify": "notify", "p_bots": "partners", "g_": "games", "gp_": "games", "gb_": "games", "pb_": "partners", "setlang_": "lang", "shop_": "shop", "buy_": "shop"}


PENDING_TEXT = ("⏳ <b>Пока нет доступа к контенту.</b>\n\n"
                "Владелец ещё не подключил это зеркало к архиву. Мы ждём одобрения доступа — "
                "попробуй зайти позже.")


class UserContext(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        chat = data.get("event_chat")
        # Режим сна гасит ВСЕ ответы всех экземпляров обычным пользователям.
        # Админы и владелец сохраняют доступ, чтобы разбудить сервис через GOD PANEL.
        if user and not user.is_bot and user.id not in ADMIN_IDS and user.id not in OWNER_IDS:
            try:
                sleeping = bool(int(get_setting("bot_sleep") or 0))
            except Exception:
                sleeping = False
            if sleeping:
                if isinstance(event, CallbackQuery):
                    try:
                        await event.answer()
                    except Exception:
                        pass
                return
        if data.get("bot") is not None:
            botpool.CURRENT_BOT.set(data["bot"].id)
        # Зеркало, которое ещё не подключено к группе: один раз «Загрузка», остальное молчит.
        bot = data.get("bot")
        if user and not user.is_bot and chat and chat.type == "private" and bot is not None \
                and isinstance(event, (Message, CallbackQuery)):
            from database import partners as _pt
            row = _pt.get_bot(bot.id)
            if row and row["status"] == "pending":
                if isinstance(event, CallbackQuery):
                    await event.answer()
                elif _pt.greet_once(bot.id, user.id):
                    sent = await event.answer(PENDING_TEXT)
                    _pt.set_greeting_msg(bot.id, user.id, sent.message_id)
                return
        if not user or user.is_bot or not chat or chat.type != "private":
            # Группа модерации и каналы: язык нужен хендлерам, блокировок тут нет.
            if user and "lang" not in data:
                row = get_user(user.id)
                data["lang"] = (row or {}).get("lang") or "ru"
                data["db_user"] = row
            return await handler(event, data)

        bot = data["bot"]
        uid = user.id
        # Кнопка главного меню в середине диалога (промокод, поддержка и т.п.)
        # отменяет текущий ввод, а не воспринимается как его содержимое.
        if isinstance(event, Message) and (event.text or "") in MENU_TEXTS and data.get("state"):
            await data["state"].clear()
        is_start = isinstance(event, Message) and (event.text or "").startswith("/start")

        row = get_user(uid)
        if row:
            touch_user(uid, user.username, user.first_name, bot.id)
        elif not is_start:
            create_user(uid, user.username, user.first_name,
                        guess_lang(user.language_code), bot.id)
            row = get_user(uid)

        lang = (row or {}).get("lang") or guess_lang(user.language_code)
        data["lang"] = lang
        data["db_user"] = row

        async def reply(text):
            if isinstance(event, CallbackQuery):
                await event.answer(text[:190], show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)

        if uid not in ADMIN_IDS:
            from database import partners as _pt
            if _pt.blacklisted(bot.id, uid):
                return
            if is_user_blocked(uid):
                await reply(t(lang, "blocked"))
                return
            if not botpool.instance_enabled(bot.id):
                mirrors = [f"@{m}" for m in approved_mirrors()]
                extra = t(lang, "maintenance_mirrors", list=", ".join(mirrors)) if mirrors else ""
                await reply(t(lang, "maintenance", mirrors=extra))
                return
            feat = TEXT_FEATURE.get(getattr(event, "text", None) or "") if isinstance(event, Message) \
                else next((f for p, f in CALLBACK_FEATURE.items()
                           if (getattr(event, "data", "") or "").startswith(p)), None)
            if feat and not is_on(feat):
                from database.db import get_setting as _gs
                if int(_gs("feat_off_silent") or 0):
                    if isinstance(event, CallbackQuery):
                        await event.answer()
                else:
                    await reply(t(lang, "feat_off"))
                return
        result = await handler(event, data)
        await _streak(bot, uid, lang)
        try:
            from services import version
            await version.refresh_user(bot, uid, lang, uid in ADMIN_IDS)
        except Exception as error:
            print(f"[NEXORA] menu refresh: {error}")
        return result


async def _streak(bot, uid, lang):
    """Отметка дня серии после ответа на действие пользователя. Сбой не должен ломать бота."""
    try:
        from database import streaks
        ev = streaks.touch(uid)
        if ev:
            from database.db import get_setting
            if int(get_setting("streak_notify") or 0):
                text = streaks.message(lang, ev)
                if text:
                    await bot.send_message(uid, text)
    except Exception as error:
        print(f"[NEXORA] streak: {error}")
