"""Команды меню: повторяют кнопки главного меню (с теми же проверками и переключателями)."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, Update

from database.content import count_content
from database.db import get_setting
from services.i18n import t

router = Router()
COMMAND_BUTTON = {"watch": "btn_watch", "upload": "btn_upload", "shop": "btn_shop",
                  "refs": "btn_refs", "tops": "btn_tops", "tasks": "btn_tasks", "vip": "btn_vip", "games": "btn_games"}


@router.message(Command(*COMMAND_BUTTON))
async def as_button(message: Message, bot, lang: str, state: FSMContext):
    """Команда = нажатие кнопки: подменяем текст и пропускаем через те же обработчики."""
    from loader import dp
    cmd = (message.text or "").split()[0].lstrip("/").split("@")[0].lower()
    fake = message.model_copy(update={"text": t(lang, COMMAND_BUTTON[cmd]), "entities": None})
    await dp.feed_update(bot, Update(update_id=0, message=fake))


def _in_group(message):
    return message.chat.id == int(get_setting("mod_chat_id") or 0)


@router.message(Command("queue"), F.chat.type.in_({"group", "supergroup"}))
async def queue(message: Message):
    if not _in_group(message):
        return
    await message.answer(f"⏳ <b>На модерации:</b> {count_content('pending')}\n"
                         f"✅ <u>Принято:</u> {count_content('approved')}\n"
                         f"🙈 <s>Скрыто:</s> {count_content('hidden')}")


@router.message(Command("stats"), F.chat.type.in_({"group", "supergroup"}))
async def stats(message: Message):
    if not _in_group(message):
        return
    from database.db import conn_ctx
    with conn_ctx() as c:
        users = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        views = c.execute("SELECT COUNT(*) n FROM views_log WHERE delivered = 1").fetchone()["n"]
    await message.answer(f"📊 <b>NEXORA</b>\n👥 Пользователей: <b>{users}</b>\n"
                         f"👀 Просмотров: <b>{views}</b>\n"
                         f"🎬 Видео: {count_content('approved')} всего принято")


@router.message(Command("help"), F.chat.type.in_({"group", "supergroup"}))
async def help_group(message: Message):
    if not _in_group(message):
        return
    await message.answer(
        "🛡 <b>Группа модерации</b>\n\n• Любой участник может принимать, отклонять, скрывать и удалять материалы кнопками.\n"
        "• Файл, отправленный сюда участником, принимается сразу и попадает в архив.\n"
        "• /queue — очередь · /stats — статистика")


@router.message(Command("video", "photo", "chat"), F.chat.type.in_({"group", "supergroup"}))
async def chat_watch(message: Message, bot, lang: str = "ru"):
    """Необязательный режим: смотреть контент прямо в чате, куда добавлен бот (включает админ)."""
    if _in_group(message) or not int(get_setting("feat_chat") or 0):
        return
    from database.db import create_user, get_user
    from handlers.content import send_content
    cmd = (message.text or "").split()[0].lstrip("/").split("@")[0].lower()
    if cmd == "chat":
        await message.answer("🎬 /video — случайное видео · 📸 /photo — случайное фото\n"
                             "Списание и награды — как в личке; сначала зайди в бота: /start.")
        return
    u = message.from_user
    row = get_user(u.id)
    if not row:
        await message.answer("Сначала открой бота в личке и нажми /start.")
        return
    await send_content(bot, message.chat.id, u.id, row.get("lang") or "ru",
                       "video" if cmd == "video" else "photo")


@router.message(Command("bonus"), F.chat.type == "private")
async def daily(message: Message, lang: str):
    """Скрытая команда (нет в меню): ежедневный бонус с серией."""
    from database.economy_ext import claim_daily
    ok, nc, streak = claim_daily(message.from_user.id)
    if nc == 0 and streak == 0:
        return                                  # функция выключена — бот молчит
    if ok:
        await message.answer(f"🎁 <b>Ежедневный бонус</b>: +{nc} NC\n🔥 Серия: <b>{streak}</b> дн. "
                             f"<i>(до 7 — чем длиннее серия, тем больше бонус)</i>")
    else:
        await message.answer("⏳ Сегодняшний бонус уже получен. Возвращайся завтра!")
