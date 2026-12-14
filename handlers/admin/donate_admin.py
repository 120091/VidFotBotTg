"""GOD PANEL → 🎁 Донат-кнопки: сумма в ⭐ → сколько монет получит донатер. Курс «своей суммы» тоже здесь."""
from aiogram import F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import get_setting, set_setting
from database.donations import add_preset, delete_preset, get_preset, list_presets, update_preset
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import kb, safe_edit

router = new_router()


def _text():
    rate = float(get_setting("donation_nc_per_star") or 0)
    lines = [f"{'🟢' if p['active'] else '⚪️'} {p['stars']}⭐ → <b>{p['nc']} NC</b>" for p in list_presets()]
    body = "\n".join(lines) if lines else "Кнопок нет: донат только на свою сумму."
    return (f"🎁 <b>Донат-кнопки</b>\n\n{body}\n\n"
            f"Своя сумма: <b>1⭐ → {rate:g} NC</b>\n"
            "Кнопки показываются в Nexora Pay и в зеркалах. Цена монет при покупке не меняется.")


@router.callback_query(F.data == "god_dn")
async def dn_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = [[(f"{'🟢' if p['active'] else '⚪️'} {p['stars']}⭐ → {p['nc']} NC", f"god_dnv_{p['id']}")]
            for p in list_presets()]
    rows += [[("➕ Добавить кнопку", "god_dn_new")], [("✏️ Курс своей суммы", "god_dn_rate")],
             back_row("god_cfg_economy")]
    await safe_edit(callback.message, _text(), kb(rows))


@router.callback_query(F.data.regexp(r"^god_dnv_\d+$"))
async def dn_view(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    p = get_preset(callback.data.rsplit("_", 1)[1])
    if not p:
        await callback.answer("Не найдено", show_alert=True)
        return
    await callback.answer()
    await safe_edit(callback.message,
                    f"🎁 Кнопка: <b>{p['stars']}⭐ → {p['nc']} NC</b>\n"
                    f"Статус: {'показывается' if p['active'] else 'скрыта'}",
                    kb([[("✏️ Изменить", f"god_dne_{p['id']}"),
                         ("⏸ Скрыть" if p["active"] else "▶️ Показать", f"god_dnt_{p['id']}")],
                        [("🗑 Удалить", f"god_dnd_{p['id']}")], back_row("god_dn")]))


@router.callback_query(F.data.regexp(r"^god_dnt_\d+$"))
async def dn_toggle(callback: CallbackQuery, state: FSMContext):
    p = get_preset(callback.data.rsplit("_", 1)[1])
    if p:
        update_preset(p["id"], active=0 if p["active"] else 1)
        audit(callback, "donate_preset_toggle", str(p["id"]))
    callback.data = f"god_dnv_{p['id']}" if p else "god_dn"
    if p:
        await dn_view(callback, state)
    else:
        await dn_home(callback, state)


@router.callback_query(F.data == "god_dn_new")
async def dn_new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.dn_new)
    await callback.answer()
    await callback.message.answer("Отправь: <code>СТАРS МОНЕТЫ</code>, например <code>100 120</code> "
                                  "(донатер отдаёт 100⭐ и получает 120 NC).")


@router.message(StateFilter(S.dn_new), F.text)
async def dn_new_save(message: Message, state: FSMContext):
    try:
        stars, nc = message.text.split()
        pid = add_preset(int(stars), int(nc))
    except ValueError as e:
        await message.answer(f"⚠️ Формат: СТАРS МОНЕТЫ. {e}")
        return
    await state.clear()
    audit(message, "donate_preset_add", str(pid), message.text)
    await message.answer("✅ Кнопка добавлена.", reply_markup=kb([back_row("god_dn")]))


@router.callback_query(F.data.regexp(r"^god_dne_\d+$"))
async def dn_edit(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.dn_edit)
    await state.update_data(pid=int(callback.data.rsplit("_", 1)[1]))
    await callback.answer()
    await callback.message.answer("Новые значения: <code>СТАРS МОНЕТЫ</code>, например <code>100 120</code>.")


@router.message(StateFilter(S.dn_edit), F.text)
async def dn_edit_save(message: Message, state: FSMContext):
    pid = (await state.get_data()).get("pid")
    try:
        stars, nc = message.text.split()
        update_preset(pid, stars=int(stars), nc=int(nc))
    except ValueError as e:
        await message.answer(f"⚠️ Формат: СТАРS МОНЕТЫ. {e}")
        return
    await state.clear()
    audit(message, "donate_preset_edit", str(pid), message.text)
    await message.answer("✅ Сохранено.", reply_markup=kb([back_row("god_dn")]))


@router.callback_query(F.data.regexp(r"^god_dnd_\d+$"))
async def dn_del(callback: CallbackQuery):
    await callback.answer()
    pid = callback.data.rsplit("_", 1)[1]
    await safe_edit(callback.message, "Удалить кнопку доната?",
                    confirm_kb(f"god_dndy_{pid}", "god_dn"))


@router.callback_query(F.data.regexp(r"^god_dndy_\d+$"))
async def dn_del_yes(callback: CallbackQuery, state: FSMContext):
    pid = callback.data.rsplit("_", 1)[1]
    delete_preset(pid)
    audit(callback, "donate_preset_delete", pid)
    await dn_home(callback, state)


@router.callback_query(F.data == "god_dn_rate")
async def dn_rate(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.dn_rate)
    await callback.answer()
    await callback.message.answer(
        f"Сколько монет за 1⭐ при донате на свою сумму? Сейчас: {float(get_setting('donation_nc_per_star') or 0):g}. "
        "Отправь число (0 — без монет).")


@router.message(StateFilter(S.dn_rate), F.text)
async def dn_rate_save(message: Message, state: FSMContext):
    try:
        v = float(message.text.replace(",", "."))
        if not 0 <= v <= 1000:
            raise ValueError("от 0 до 1000")
    except ValueError as e:
        await message.answer(f"⚠️ Нужно число: {e}")
        return
    set_setting("donation_nc_per_star", v)
    await state.clear()
    audit(message, "donate_rate", str(v))
    await message.answer("✅ Курс сохранён.", reply_markup=kb([back_row("god_dn")]))
