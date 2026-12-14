"""🎁 Подарок NC другу и 🔔 личный переключатель рассылок. Оба можно выключить в GOD PANEL."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database import gifts
from database.db import InsufficientFunds, find_user, get_setting, get_user
from handlers.common import esc, kb
from services import botpool
from services.features import is_on

router = Router(name="gifts")


class G(StatesGroup):
    target = State()
    amount = State()


def _t(lang, ru, en):
    return en if lang == "en" else ru


@router.message(Command("gift"))
@router.callback_query(F.data == "p_gift")
async def gift_start(event, lang: str, state: FSMContext):
    msg = event.message if isinstance(event, CallbackQuery) else event
    if isinstance(event, CallbackQuery):
        await event.answer()
    if not is_on("transfer"):
        return await msg.answer(_t(lang, "Извините, данная функция сейчас недоступна.", "Sorry, this feature is unavailable right now."))
    mn, fee, cap = int(get_setting("gift_min") or 1), int(get_setting("gift_fee_pct") or 0), int(get_setting("gift_daily_cap") or 0)
    await state.set_state(G.target)
    await msg.answer(_t(
        lang, f"🎁 <b>Подарок другу</b>\n\nОтправь <b>@username</b> или ID получателя (он должен был запускать бота).\n\n"
              f"<i>От {mn} NC · комиссия {fee}% · лимит {cap or '∞'} NC в сутки. /cancel — отмена.</i>",
        f"🎁 <b>Gift to a friend</b>\n\nSend the recipient’s <b>@username</b> or ID (they must have started the bot).\n\n"
        f"<i>Min {mn} NC · fee {fee}% · daily limit {cap or '∞'} NC. /cancel to stop.</i>"))


@router.message(G.target, F.text)
async def gift_target(message: Message, lang: str, state: FSMContext):
    u = find_user(message.text)
    if not u or u["user_id"] == message.from_user.id:
        return await message.answer(_t(lang, "😕 Не нашёл такого пользователя. Попробуй ещё раз или /cancel.",
                                       "😕 User not found. Try again or /cancel."))
    await state.update_data(to=u["user_id"])
    await state.set_state(G.amount)
    bal = (get_user(message.from_user.id) or {}).get("coins", 0)
    await message.answer(_t(lang, f"Кому: <b>{esc(u.get('first_name') or u['user_id'])}</b>\nСколько NC отправить? У тебя: <u>{bal} NC</u>.",
                            f"To: <b>{esc(u.get('first_name') or u['user_id'])}</b>\nHow many NC? You have: <u>{bal} NC</u>."))


@router.message(G.amount, F.text)
async def gift_amount(message: Message, lang: str, state: FSMContext):
    if not message.text.strip().isdigit():
        return await message.answer(_t(lang, "Нужно целое число, например 20.", "Enter a whole number, e.g. 20."))
    amount = int(message.text.strip())
    d = await state.get_data()
    why = gifts.check(message.from_user.id, d["to"], amount)
    if why:
        return await message.answer("⚠️ " + why)
    fee = gifts.fee_for(amount)
    await state.update_data(amount=amount)
    await message.answer(_t(lang, f"Отправить <b>{amount} NC</b>? Получатель получит <u>{amount - fee} NC</u> (комиссия {fee}).",
                            f"Send <b>{amount} NC</b>? They get <u>{amount - fee} NC</u> (fee {fee})."),
                         reply_markup=kb([[(_t(lang, "✅ Отправить", "✅ Send"), "gift_yes"),
                                           (_t(lang, "✖️ Отмена", "✖️ Cancel"), "gift_no")]]))


@router.callback_query(F.data == "gift_no")
async def gift_no(callback: CallbackQuery, state: FSMContext, lang: str):
    await state.clear()
    await callback.answer(_t(lang, "Отменено", "Cancelled"))
    try:
        await callback.message.delete()
    except Exception:
        pass


@router.callback_query(F.data == "gift_yes")
async def gift_yes(callback: CallbackQuery, state: FSMContext, lang: str):
    d = await state.get_data()
    await state.clear()
    if not d.get("to") or not d.get("amount"):
        return await callback.answer()
    uid = callback.from_user.id
    why = gifts.check(uid, d["to"], d["amount"])
    if why:
        return await callback.answer(why[:190], show_alert=True)
    try:
        got, fee = gifts.send(uid, d["to"], d["amount"])
    except InsufficientFunds:
        return await callback.answer(_t(lang, "Не хватает NC.", "Not enough NC."), show_alert=True)
    await callback.answer("🎁")
    await callback.message.edit_text(_t(lang, f"🎁 Отправлено: <b>{d['amount']} NC</b> (получатель получил {got}).",
                                        f"🎁 Sent: <b>{d['amount']} NC</b> (received {got})."))
    rl = (get_user(d["to"]) or {}).get("lang") or "ru"
    await botpool.notify_user(d["to"], _t(rl, f"🎁 <b>Тебе подарок!</b> {esc(callback.from_user.full_name)} отправил(а) <b>{got} NC</b>.",
                                          f"🎁 <b>A gift for you!</b> {esc(callback.from_user.full_name)} sent <b>{got} NC</b>."))


# ---------- рассылки ----------

@router.callback_query(F.data == "p_notify")
async def notify_toggle(callback: CallbackQuery, lang: str):
    if not is_on("notify"):
        return await callback.answer(_t(lang, "Недоступно.", "Unavailable."), show_alert=True)
    on = gifts.notify_on(callback.from_user.id)
    gifts.set_notify(callback.from_user.id, not on)
    await callback.answer(_t(lang, "🔕 Рассылки отключены" if on else "🔔 Рассылки включены",
                             "🔕 Broadcasts off" if on else "🔔 Broadcasts on"), show_alert=True)
    try:
        from handlers.profile import profile_markup
        await callback.message.edit_reply_markup(reply_markup=profile_markup(lang, callback.from_user.id))
    except Exception:
        pass
