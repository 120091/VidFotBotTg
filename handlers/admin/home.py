from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.content import count_content, count_reported
from database.db import get_setting, set_setting
from config import OWNER_IDS
from database.social import list_mirror_submissions, ticket_counts
from database.tasks import count_submissions
from handlers.admin.base import audit, new_router
from handlers.common import kb, menu_btn, safe_edit

router = new_router()
public = Router()     # ловит попытки не-админов и отвечает отказом


def home_text():
    tc = ticket_counts()
    open_t = tc.get("new", 0) + tc.get("in_progress", 0)
    return ("👑 <b>NEXORA · GOD PANEL</b>\n\n"
            f"📥 Материалов на модерации: <b>{count_content('pending')}</b>\n"
            f"🚩 Жалоб: <b>{count_reported()}</b>\n"
            f"📸 Отчётов по заданиям: <b>{count_submissions('pending')}</b>\n"
            f"🆘 Открытых обращений: <b>{open_t}</b>\n"
            f"🪞 Заявок на зеркала: <b>{len(list_mirror_submissions('pending', 50))}</b>")


PAGES = ["Главное", "Экономика и рост"]
_PAGE_ROWS = [
    [[("👥 Пользователи", "god_users"), ("📥 Контент", "god_content")],
     [("📋 Задания", "god_tasks"), ("🆘 Поддержка", "god_tickets")],
     [("💳 Платежи", "god_pay"), ("📊 Аналитика", "god_an_7")],
     [("🪞 Зеркала", "god_mirrors"), ("📥 Заявки на зеркала", "god_msub")],
     [("⚙️ Система", "god_more"), ("❓ Справка", "god_help")]],
    [[("💰 Экономика", "god_cfg_economy"), ("⭐ Опыт", "god_cfg_xp")],
     [("🎉 События", "god_events"), ("🎁 Промокоды", "god_promos")],
     [("💎 VIP и топы", "god_cfg_vip"), ("👥 Рефералы", "god_cfg_referrals")],
     [("🏁 Цели друзей", "god_goals"), ("🔥 Серия дней", "god_cfg_streak")],
     [("🎮 Игры", "god_games"), ("🎁 Подарки и рассылки", "god_cfg_gifts")]],
]

HELP_TEXT = (
    "❓ <b>Коротко о разделах</b>\n\n"
    "👥 <b>Пользователи</b> — поиск по ID/username, баланс, VIP, серия, платежи.\n"
    "📥 <b>Контент</b> — очередь модерации, принятые, скрытые и жалобы.\n"
    "📋 <b>Задания</b> — проверка отчётов; 🆘 <b>Поддержка</b> — обращения.\n"
    "💳 <b>Платежи</b> — оплаты звёздами и криптой; 📊 <b>Аналитика</b> — рост и деньги.\n"
    "🪞 <b>Зеркала</b> — свои и чужие боты, отчёт и журнал.\n\n"
    "💰 <b>Экономика</b> — цены, награды, пакеты NC.\n"
    "⭐ <b>Опыт</b> — сколько XP даётся за действия.\n"
    "🎁 <b>Подарки и рассылки</b> — подарки NC и сообщения всем.\n"
    "⚙️ <b>Система</b> — настройки, функции, тексты, журнал, бэкап и здоровье.\n\n"
    "<i>Если кнопка не отвечает — нажми /admin, панель откроется заново.</i>"
)


def home_kb(page=0):
    page = max(0, min(page, len(PAGES) - 1))
    n = len(PAGES)
    nav = [("◀️", f"god_home_{(page - 1) % n}", "primary"),
           (f"{page + 1}/{n}", "god_sleep_toggle", "success"),
           ("▶️", f"god_home_{(page + 1) % n}", "primary")]
    return kb(_PAGE_ROWS[page] + [nav])


def more_kb():
    return kb([
        [("⚙️ Настройки", "god_sys"), ("🧩 Функции", "god_feat")],
        [("🎛 Интерфейс", "god_cfg_interface"), ("🎨 Стикеры", "god_stickers")],
        [("✨ Эмодзи", "god_emoji"), ("🛡 Модераторы", "god_mods_7")],
        [("📨 Рассылка", "god_bc"), ("🤖 Авторассылки", "god_ap")],
        [("🤖 Боты-зеркала", "god_pbots"), ("📥 Группы", "god_groups")],
        [("✏️ Тексты бота", "god_tx")],
        [("🧾 Журнал действий", "god_log_0"), ("📤 Экспорт CSV", "god_exp")],
        [("🩺 Здоровье", "god_health")],
        [("⬅️ Назад", "god_home_0", "primary")],
    ])


@router.message(Command("admin"))
async def admin_cmd(message: Message, state: FSMContext):
    await state.clear()
    if message.chat.type != "private":
        await message.answer("Панель открывается только в личных сообщениях с ботом.")
        return
    await message.answer(home_text(), reply_markup=home_kb())


@router.message(menu_btn("btn_admin"), F.chat.type == "private")
async def admin_btn(message: Message, state: FSMContext):
    await admin_cmd(message, state)


@router.callback_query(F.data == "god_sleep_toggle")
async def sleep_toggle(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in OWNER_IDS:
        await callback.answer("⛔", show_alert=True)
        return
    await state.clear()
    sleeping = not bool(int(get_setting("bot_sleep") or 0))
    set_setting("bot_sleep", 1 if sleeping else 0)
    audit(callback, "bot_sleep", details="sleep" if sleeping else "awake")
    await callback.answer("😴 Боты уснули: основной, зеркала и Nexora Pay." if sleeping
                          else "☀️ Боты проснулись: основной, зеркала и Nexora Pay.")
    await safe_edit(callback.message, home_text(), home_kb(0))


@router.callback_query(F.data.regexp(r"^god_home(_\d)?$"))
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    page = int(callback.data[9:]) if len(callback.data) > 8 else 0
    await safe_edit(callback.message, home_text(), home_kb(page))


@router.callback_query(F.data == "god_more")
async def more(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit(callback.message,
                    "⚙️ <b>Система</b>\n\nВсё служебное: настройки, оформление, рассылки, "
                    "журнал и состояние бота.", more_kb())


@router.callback_query(F.data == "god_help")
async def help_cb(callback: CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message, HELP_TEXT,
                    kb([[("⬅️ Назад", "god_home_0", "primary")]]))


# ---------- защита от подмены callback ----------

@public.callback_query(F.data.startswith(("god_", "tsub_", "gmod_")))
async def deny_callback(callback: CallbackQuery):
    await callback.answer("⛔ Нет доступа.", show_alert=True)


@public.message(Command("admin"))
async def deny_message(message: Message):
    await message.answer("⛔ Нет доступа.")
