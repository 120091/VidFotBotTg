import asyncio

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.social import broadcast_audience_info, create_broadcast, get_broadcast, list_broadcasts
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, kb, safe_edit
from services import broadcast as bc

router = new_router()
PENDING = {}          # admin_id -> {...}
TASKS = set()


@router.callback_query(F.data == "god_bc")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    info = broadcast_audience_info()
    last = list_broadcasts(3)
    hist = "\n".join(f"#{b['id']} {b['created_at'][5:16]} · {b['status']} · ✅{b['sent']} 🚫{b['blocked']} ⚠️{b['failed']}"
                     for b in last) or "—"
    await safe_edit(
        callback.message,
        "📨 <b>Рассылка пользователям</b>\n\n"
        f"👥 Всего в базе: {info['total']}\n✅ Получат: <b>{info['reachable']}</b>\n"
        f"🚫 Остановили бота: {info['stopped']} · заблокированы админами: {info['banned']}\n\n"
        f"Последние рассылки:\n{hist}",
        kb([[("✍️ Создать рассылку", "god_bc_new")], back_row()]))


@router.callback_query(F.data == "god_bc_new")
async def new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.bc_msg)
    await callback.answer()
    await callback.message.answer(
        "Отправь сообщение для рассылки: текст, фото или видео с подписью.\n"
        "Форматирование Telegram и ссылки сохранятся. /cancel — отмена")


@router.message(S.bc_msg)
async def got_message(message: Message, bot, state: FSMContext):
    if not (message.text or message.photo or message.video):
        await message.answer("⚠️ Поддерживаются текст, фото и видео.")
        return
    PENDING[message.from_user.id] = {
        "chat": message.chat.id, "msg": message.message_id,
        "text": (message.text, message.entities) if message.text else None,
        "button": (None, None)}
    await message.answer("👆 Так увидят пользователи (предпросмотр ниже):")
    await bot.copy_message(message.chat.id, message.chat.id, message.message_id)
    await state.set_state(S.bc_btn)
    await message.answer(
        "Добавить inline-кнопку со ссылкой?\nОтправь: <code>Текст кнопки | https://ссылка</code>",
        reply_markup=kb([[("➡️ Без кнопки", "god_bc_nobtn")]]))


async def confirm_screen(target, admin_id, bot):
    p = PENDING[admin_id]
    info = broadcast_audience_info()
    markup = bc.button_markup(*p["button"])
    await bot.copy_message(p["chat"], p["chat"], p["msg"], reply_markup=markup)
    await bot.send_message(
        p["chat"], f"📨 Отправить это сообщение <b>{info['reachable']}</b> пользователям?",
        reply_markup=confirm_kb("god_bc_go", "god_home", "🚀 Отправить"))


@router.message(S.bc_btn, F.text)
async def got_button(message: Message, bot, state: FSMContext):
    if "|" not in message.text:
        await message.answer("⚠️ Формат: <code>Текст | https://ссылка</code>")
        return
    text, url = [x.strip() for x in message.text.split("|", 1)]
    if not url.startswith(("http://", "https://", "tg://")) or not text:
        await message.answer("⚠️ Ссылка должна начинаться с https://")
        return
    PENDING[message.from_user.id]["button"] = (text[:60], url)
    await confirm_screen(message, message.from_user.id, bot)


@router.callback_query(F.data == "god_bc_nobtn", S.bc_btn)
async def no_button(callback: CallbackQuery, bot):
    await callback.answer()
    await confirm_screen(callback.message, callback.from_user.id, bot)


@router.callback_query(F.data == "god_bc_go", S.bc_btn)
async def go(callback: CallbackQuery, bot, state: FSMContext):
    p = PENDING.pop(callback.from_user.id, None)
    await state.clear()
    if not p:
        await callback.answer("Черновик утерян, создай заново.", show_alert=True)
        return
    info = broadcast_audience_info()
    bid = create_broadcast(callback.from_user.id, p["chat"], p["msg"], info["reachable"],
                           *p["button"])
    audit(callback, "broadcast", f"bc:{bid}", f"аудитория {info['reachable']}")
    await callback.answer("Запущено")
    status = await callback.message.answer(
        f"📨 Рассылка #{bid} запущена…", reply_markup=kb([[("🛑 Остановить", f"god_bc_stop_{bid}")]]))

    async def progress(b, final):
        text = bc.report_text(b, running=not final)
        try:
            await status.edit_text(text, reply_markup=None if final else
                                   kb([[("🛑 Остановить", f"god_bc_stop_{bid}")]]))
        except Exception:
            pass
        if final:
            await bot.send_message(p["chat"], text)

    task = asyncio.create_task(bc.run_broadcast(bid, p["chat"], p["msg"], p["text"], p["button"], progress))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)


@router.callback_query(F.data.regexp(r"^god_bc_stop_\d+$"))
async def stop(callback: CallbackQuery):
    bc.STOP.add(int(callback.data.rsplit("_", 1)[1]))
    audit(callback, "broadcast_stop", f"bc:{callback.data.rsplit('_', 1)[1]}")
    await callback.answer("Останавливаю…")
