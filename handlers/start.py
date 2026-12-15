from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from config import ADMIN_IDS
from database.db import create_user, get_setting, get_user, guess_lang, set_lang, SUPPORTED_LANGS
from database.referrals import register_referral
from handlers.common import is_admin, kb
from keyboards.user import main_keyboard
from services import botpool
from services.i18n import LANG_NAMES, PICK_LANG_TEXT, t, variants
from services.stickers import send_sticker

router = Router()


def lang_keyboard(prefix="lang_"):
    items = [(LANG_NAMES[c], f"{prefix}{c}") for c in SUPPORTED_LANGS]
    return kb([items[i:i + 2] for i in range(0, len(items), 2)])


@router.message(CommandStart())
async def start(message: Message, bot, state: FSMContext):
    await state.clear()
    u = message.from_user
    lang = guess_lang(u.language_code)
    is_new = create_user(u.id, u.username, u.first_name, lang, bot.id)
    row = get_user(u.id)
    lang = row.get("lang") or lang

    from database.db import is_user_blocked
    if is_user_blocked(u.id):
        await message.answer(t(lang, "blocked"))
        return

    parts = (message.text or "").split(maxsplit=1)
    reward_info = None
    referrer_id = None
    if is_new and len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            referrer_id = int(parts[1][4:])
            reward_info = register_referral(referrer_id, u.id)
        except ValueError:
            pass

    if is_new:
        # Новый пользователь: сначала только выбор языка, приветствие — после выбора.
        await message.answer(PICK_LANG_TEXT, reply_markup=lang_keyboard("setlang_"))
    else:
        await send_home(message, u, lang, is_admin(u.id))

    if reward_info and referrer_id:
        ref_user = get_user(referrer_id) or {}
        await botpool.notify_user(
            referrer_id,
            t(ref_user.get("lang") or "ru", "ref_joined", reward=reward_info["reward"]))


async def send_home(message, u, lang, admin):
    """Современная главная: «Быстрое меню» (reply-клавиатура) + карточка с баннером и цветными кнопками."""
    from database import streaks
    from database.db import get_balance, vip_info
    from services import theme
    if not theme.modern():
        _set_panel(_cur_bot_id(), u.id, False)
        await message.answer(t(lang, "welcome_admin" if admin else "welcome_back"),
                             reply_markup=main_keyboard(lang, admin))
        return
    _set_panel(_cur_bot_id(), u.id, False)
    await message.answer("⚡ " + t(lang, "menu_quick"), reply_markup=main_keyboard(lang, admin))
    from handlers.common import role_badge
    text = theme.home_card(lang, (u.first_name or "—")[:30].replace("<", "‹"), get_balance(u.id),
                           streaks.info(u.id)["streak"], vip_info(u.id)["active"],
                           role=role_badge(u.id))
    rows = [[(t(lang, "btn_shop"), "shop_home"), (t(lang, "btn_games"), "g_home")],
            [(t(lang, "btn_promo"), "p_promo"), (t(lang, "btn_bots"), "p_bots")],
            [(t(lang, "btn_lang"), "p_lang")]]
    banner = (get_setting("banner_file_id") or "").strip()
    try:
        if banner:
            await message.answer_photo(banner, caption=text[:1024], reply_markup=kb(rows))
            return
    except Exception:
        pass
    await message.answer(text, reply_markup=kb(rows))


async def _show_panel(target, lang, admin, edit=False):
    """Возвращает нижнюю панель (reply-клавиатуру)."""
    text = "⚡ " + t(lang, "menu_quick") + "\n\n<i>Панель вернулась. Спрятать — кнопка ниже.</i>"
    if edit:
        try:
            await target.edit_text(text, reply_markup=main_keyboard(lang, admin))
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=main_keyboard(lang, admin))


def _cur_bot_id():
    """id бота, который обрабатывает апдейт (основной или зеркало)."""
    from services import botpool
    return int(botpool.CURRENT_BOT.get() or 0)


def _panel_hidden(bot_id, user_id):
    from database import ui_state
    try:
        return ui_state.get_msg(bot_id, user_id, "panel") == 1
    except Exception:
        return False


def _set_panel(bot_id, user_id, hidden):
    from database import ui_state
    try:
        ui_state.set_msg(bot_id, user_id, "panel", 1 if hidden else 0)
    except Exception:
        pass


async def _hide_panel(target, bot_id, user_id):
    """Прячет нижнюю панель."""
    _set_panel(bot_id, user_id, True)
    await target.answer("🙈 Панель убрана. Вернуть — кнопка «☰ Меню» рядом с полем ввода "
                        "или команда /menu.", reply_markup=ReplyKeyboardRemove())
    await target.answer("☰ Меню", reply_markup=kb([[("☰ Показать меню", "ui_show")]]))


@router.message(Command("menu"))
async def toggle_panel(message: Message, lang: str, state: FSMContext, bot):
    """☰ Меню из кнопки Telegram рядом с полем ввода: панель появляется и убирается."""
    await state.clear()
    if _panel_hidden(bot.id, message.from_user.id):
        await _show_panel(message, lang, is_admin(message.from_user.id))
        _set_panel(bot.id, message.from_user.id, False)
    else:
        await _hide_panel(message, bot.id, message.from_user.id)


@router.callback_query(F.data == "ui_show")
async def show_panel_cb(callback: CallbackQuery, lang: str, bot):
    await callback.answer()
    await _show_panel(callback.message, lang, is_admin(callback.from_user.id), edit=True)
    _set_panel(bot.id, callback.from_user.id, False)


@router.callback_query(F.data == "ui_hide")
async def hide_panel_cb(callback: CallbackQuery, lang: str, bot):
    await callback.answer()
    await _hide_panel(callback.message, bot.id, callback.from_user.id)


@router.message(Command("setbanner"))
async def set_banner(message: Message):
    """Владелец: ответьте командой на фото — оно станет баннером главной. `/setbanner off` — убрать."""
    from config import OWNER_IDS
    from database.db import set_setting
    if message.from_user.id not in OWNER_IDS:
        return
    if "off" in (message.text or ""):
        set_setting("banner_file_id", "")
        await message.answer("Баннер убран.")
        return
    src = message.reply_to_message or message
    if not src.photo:
        await message.answer("Ответьте командой /setbanner на фото (или пришлите фото с подписью /setbanner).")
        return
    set_setting("banner_file_id", src.photo[-1].file_id)
    await message.answer("✅ Баннер главной установлен. Он виден при /start.")


@router.callback_query(F.data.startswith("setlang_") | F.data.startswith("lang_"))
async def choose_lang(callback: CallbackQuery, state: FSMContext):
    code = callback.data.split("_", 1)[1]
    if code not in SUPPORTED_LANGS:
        await callback.answer()
        return
    set_lang(callback.from_user.id, code)
    from services import commands
    await commands.for_user(callback.bot, callback.from_user.id, code)
    await callback.answer(t(code, "lang_set"))
    try:
        await callback.message.delete()
    except Exception:
        pass
    admin = is_admin(callback.from_user.id)
    if callback.data.startswith("setlang_"):      # онбординг: язык выбран → теперь приветствие
        bonus = int(get_setting("start_bonus"))
        await callback.message.answer(t(code, "welcome_new", bonus=bonus), reply_markup=main_keyboard(code, admin))
        await send_sticker(callback.bot, callback.from_user.id, "welcome")
    else:
        await callback.message.answer(t(code, "menu"), reply_markup=main_keyboard(code, admin))


@router.message(Command("menu"))
async def menu_cmd(message: Message, lang: str, state: FSMContext):
    await state.clear()
    await message.answer(t(lang, "menu"),
                         reply_markup=main_keyboard(lang, is_admin(message.from_user.id)))


@router.callback_query(F.data == "menu")
async def menu_cb(callback: CallbackQuery, lang: str, state: FSMContext):
    await state.clear()
    await callback.answer()
    await callback.message.answer(
        t(lang, "menu"), reply_markup=main_keyboard(lang, is_admin(callback.from_user.id)))


@router.message(Command("cancel"))
async def cancel_cmd(message: Message, lang: str, state: FSMContext):
    await state.clear()
    await message.answer(t(lang, "cancelled"),
                         reply_markup=main_keyboard(lang, is_admin(message.from_user.id)))
