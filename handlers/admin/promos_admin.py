"""GOD PANEL: промокоды — три типа (монеты / VIP / всё вместе), мастер создания, правка, удаление."""
import random
import string
from datetime import timedelta

from aiogram import F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import DT_FMT, utcnow
from database.social import (
    create_promo, delete_promo, get_promo, list_promos, promo_users, update_promo,
)
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, kb, safe_edit

router = new_router()
TYPES = {"nc": "🪙 Монеты", "vip": "💎 VIP", "both": "🎁 Монеты + VIP"}


def _kind(p):
    return "both" if p["reward_nc"] and p["vip_days"] else ("nc" if p["reward_nc"] else "vip")


def _card(p):
    lim = f"{p['uses']} из {p['max_uses']}" if p["max_uses"] else f"{p['uses']} (без лимита)"
    parts = []
    if p["reward_nc"]:
        parts.append(f"🪙 <b>{p['reward_nc']} NC</b>")
    if p["vip_days"]:
        parts.append(f"💎 <b>VIP {p['vip_days']} дн.</b>")
    return (f"🎁 <b>{esc(p['code'])}</b> · {TYPES[_kind(p)]}\n\n"
            f"Награда: {' + '.join(parts)}\n"
            f"Активаций: <b>{lim}</b>\n"
            f"Действует до: <b>{p['expires_at'] or 'без срока'}</b>\n"
            f"Статус: {'🟢 включён' if p['active'] else '⚪️ выключен'}")


def _card_kb(p):
    c = p["code"]
    return kb([
        [("⏸ Выключить" if p["active"] else "▶️ Включить", f"god_prt_{c}"),
         ("👥 Кто активировал", f"god_pru_{c}")],
        [("✏️ NC", f"god_pre_nc_{c}"), ("✏️ VIP-дни", f"god_pre_vip_{c}")],
        [("✏️ Лимит", f"god_pre_lim_{c}"), ("✏️ Срок", f"god_pre_exp_{c}")],
        [("🗑 Удалить", f"god_prd_{c}")], back_row("god_promos")])


@router.callback_query(F.data == "god_promos")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = []
    for p in list_promos(20):
        lim = f"/{p['max_uses']}" if p["max_uses"] else ""
        icon = {"nc": "🪙", "vip": "💎", "both": "🎁"}[_kind(p)]
        rows.append([(f"{'🟢' if p['active'] else '⚪️'} {icon} {p['code']} · {p['uses']}{lim}", f"god_pr_{p['code']}")])
    rows += [[("➕ Создать промокод", "god_pr_new")], back_row()]
    await safe_edit(
        callback.message,
        "🎁 <b>Промокоды</b>\n\n<i>Три типа: монеты, VIP или всё вместе. Один человек — одна активация "
        "каждого кода. Нажми на код, чтобы изменить, выключить или удалить.</i>", kb(rows))


# ---------- мастер создания ----------

@router.callback_query(F.data == "god_pr_new")
async def new_start(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit(callback.message, "➕ <b>Новый промокод</b>\n\nЧто он будет давать?",
                    kb([[("🪙 Монеты", "god_prn_nc"), ("💎 VIP", "god_prn_vip")],
                        [("🎁 Монеты + VIP", "god_prn_both")], back_row("god_promos")]))


@router.callback_query(F.data.regexp(r"^god_prn_(nc|vip|both)$"))
async def new_type(callback: CallbackQuery, state: FSMContext):
    kind = callback.data.rsplit("_", 1)[1]
    await state.set_state(S.pr_code)
    await state.update_data(kind=kind)
    await callback.answer()
    await callback.message.answer(
        "Введи <b>код</b> (латиница и цифры) или отправь <code>-</code>, чтобы я придумал сам.")


def _rand_code():
    return "NX" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


@router.message(StateFilter(S.pr_code), F.text)
async def new_code(message: Message, state: FSMContext):
    code = message.text.strip()
    code = _rand_code() if code == "-" else code.upper()
    if get_promo(code):
        await message.answer("⚠️ Такой код уже есть. Введи другой.")
        return
    await state.update_data(code=code)
    kind = (await state.get_data())["kind"]
    if kind == "vip":
        await state.update_data(nc=0)
        await state.set_state(S.pr_vip)
        await message.answer("Сколько <b>дней VIP</b> даёт код?")
    else:
        await state.set_state(S.pr_nc)
        await message.answer("Сколько <b>монет (NC)</b> даёт код?")


def _num(text):
    t = (text or "").strip()
    if not t.isdigit():
        raise ValueError("Нужно целое число, например 50.")
    return int(t)


@router.message(StateFilter(S.pr_nc), F.text)
async def new_nc(message: Message, state: FSMContext):
    try:
        n = _num(message.text)
        if n < 1:
            raise ValueError("Минимум 1 NC.")
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    await state.update_data(nc=n)
    if (await state.get_data())["kind"] == "both":
        await state.set_state(S.pr_vip)
        await message.answer("Сколько <b>дней VIP</b> добавить?")
    else:
        await state.update_data(vip=0)
        await state.set_state(S.pr_limit)
        await message.answer("Сколько человек могут активировать? <code>0</code> — без ограничения.")


@router.message(StateFilter(S.pr_vip), F.text)
async def new_vip(message: Message, state: FSMContext):
    try:
        n = _num(message.text)
        if n < 1:
            raise ValueError("Минимум 1 день.")
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    await state.update_data(vip=n)
    await state.set_state(S.pr_limit)
    await message.answer("Сколько человек могут активировать? <code>0</code> — без ограничения.")


@router.message(StateFilter(S.pr_limit), F.text)
async def new_limit(message: Message, state: FSMContext):
    try:
        n = _num(message.text)
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    await state.update_data(limit=n)
    await state.set_state(S.pr_days)
    await message.answer("На сколько <b>дней</b> промокод действует? <code>0</code> — бессрочно.")


@router.message(StateFilter(S.pr_days), F.text)
async def new_days(message: Message, state: FSMContext):
    try:
        days = _num(message.text)
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    d = await state.get_data()
    exp = (utcnow() + timedelta(days=days)).strftime(DT_FMT) if days else None
    try:
        code = create_promo(d["code"], d.get("nc", 0), d.get("vip", 0), d["limit"], exp, message.from_user.id)
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    await state.clear()
    audit(message, "promo_create", code, f"{d.get('nc', 0)} NC, {d.get('vip', 0)} дн., лимит {d['limit']}")
    p = get_promo(code)
    await message.answer("✅ Промокод создан!\n\n" + _card(p) + f"\n\nКод для пользователей: <code>{esc(code)}</code>",
                         reply_markup=kb([back_row("god_promos")]))


# ---------- карточка и правка ----------

@router.callback_query(F.data.regexp(r"^god_pr_[A-Za-z0-9_-]+$"))
async def view(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    p = get_promo(callback.data[len("god_pr_"):])
    if not p:
        await callback.answer("Не найден", show_alert=True)
        return
    await callback.answer()
    await safe_edit(callback.message, _card(p), _card_kb(p))


@router.callback_query(F.data.regexp(r"^god_prt_"))
async def toggle(callback: CallbackQuery, state: FSMContext):
    p = get_promo(callback.data[len("god_prt_"):])
    if p:
        update_promo(p["code"], active=0 if p["active"] else 1)
        audit(callback, "promo_toggle", p["code"])
        p = get_promo(p["code"])
        await callback.answer("Готово")
        await safe_edit(callback.message, _card(p), _card_kb(p))


@router.callback_query(F.data.regexp(r"^god_pru_"))
async def users(callback: CallbackQuery):
    code = callback.data[len("god_pru_"):]
    rows = promo_users(code)
    await callback.answer()
    lines = [f"• {esc(r['first_name'] or '—')}{(' @' + esc(r['username'])) if r['username'] else ''} "
             f"<code>{r['user_id']}</code>" for r in rows]
    await safe_edit(callback.message, f"👥 <b>Активировали {esc(code)}</b>\n\n" + ("\n".join(lines) or "Пока никто."),
                    kb([back_row(f"god_pr_{code}")]))


_FIELDS = {"nc": ("reward_nc", "Новое количество монет (0 — убрать монеты):"),
           "vip": ("vip_days", "Новое число дней VIP (0 — убрать VIP):"),
           "lim": ("max_uses", "Новый лимит активаций (0 — без лимита):"),
           "exp": ("expires_at", "Через сколько дней код перестанет действовать? (0 — бессрочно):")}


@router.callback_query(F.data.regexp(r"^god_pre_(nc|vip|lim|exp)_"))
async def edit_ask(callback: CallbackQuery, state: FSMContext):
    _, _, field, code = callback.data.split("_", 3)
    await state.set_state(S.pr_edit)
    await state.update_data(code=code, field=field)
    await callback.answer()
    await callback.message.answer(_FIELDS[field][1])


@router.message(StateFilter(S.pr_edit), F.text)
async def edit_save(message: Message, state: FSMContext):
    d = await state.get_data()
    try:
        n = _num(message.text)
        col = _FIELDS[d["field"]][0]
        val = (utcnow() + timedelta(days=n)).strftime(DT_FMT) if col == "expires_at" and n else \
            (None if col == "expires_at" else n)
        update_promo(d["code"], **{col: val})
    except ValueError as e:
        await message.answer(f"⚠️ {e}")
        return
    await state.clear()
    audit(message, "promo_edit", d["code"], f"{d['field']}={message.text}")
    p = get_promo(d["code"])
    await message.answer("✅ Сохранено.\n\n" + _card(p), reply_markup=_card_kb(p))


@router.callback_query(F.data.regexp(r"^god_prd_"))
async def delete_ask(callback: CallbackQuery):
    code = callback.data[len("god_prd_"):]
    await callback.answer()
    await safe_edit(callback.message, f"Удалить промокод <b>{esc(code)}</b>? Уже выданные награды останутся.",
                    confirm_kb(f"god_prdy_{code}", f"god_pr_{code}"))


@router.callback_query(F.data.regexp(r"^god_prdy_"))
async def delete_yes(callback: CallbackQuery, state: FSMContext):
    code = callback.data[len("god_prdy_"):]
    delete_promo(code)
    audit(callback, "promo_delete", code)
    await home(callback, state)
