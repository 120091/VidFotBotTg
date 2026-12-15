from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS
from database.content import get_user_content_stats
from database.db import (
    InsufficientFunds,
    block_user,
    change_coins,
    find_user,
    get_block_info,
    get_economy_history,
    get_user,
    get_user_title,
    parse_dt,
    set_user_title,
    unblock_user,
    vip_grant,
    vip_info,
    vip_revoke,
)
from database.referrals import list_referred, referral_overview
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, fmt_dt, kb, safe_edit
from services import botpool

router = new_router()


def _streak(uid):
    from database import streaks
    i = streaks.info(uid)
    return f"{i['streak']} дн. (рекорд {i['best']}, всего дней {i['days_total']})"


def card(uid):
    u = get_user(uid)
    if not u:
        return None, None
    cs = get_user_content_stats(uid)
    ro = referral_overview(uid)
    vip = vip_info(uid)
    blk = get_block_info(uid)
    reg = fmt_dt(parse_dt(u.get("registered_at"))) if u.get("registered_at") else "до обновления"
    text = (f"👤 <b>{esc(u.get('first_name') or '—')}</b> "
            f"{('@' + esc(u['username'])) if u.get('username') else '(без username)'}\n"
            f"🆔 <code>{uid}</code>{' · 👑 админ' if uid in ADMIN_IDS else ''}\n"
            f"🌐 Язык: {u.get('lang') or '—'} · 📅 Регистрация: {reg}\n\n"
            f"🪙 Баланс: <b>{u['coins']} NC</b>\n"
            f"👀 Просмотрено: 📸 {u['photos_viewed']} · 🎬 {u['videos_viewed']}\n"
            f"📤 Загружено: {cs['total']} (✅ {cs['approved']} · ❌ {cs['rejected']} · ⏳ {cs['pending']} · 🙈 {cs['hidden']})\n"
            f"👥 Рефералов: {ro['total']} (активных {ro['active']}) · NC с них: "
            f"{ro['reg_nc'] + ro['act_nc']}\n"
            f"💎 VIP: {('до ' + fmt_dt(vip['until'])) if vip['active'] else 'нет'}\n"
            f"🔥 Серия: {_streak(uid)}\n"
            f"🏷 Звание: {esc(get_user_title(uid) or '—')}\n"
            f"🚫 Блокировка: {('да — ' + esc(blk['reason'])) if blk else 'нет'}"
            f"{' · бот остановлен пользователем' if u.get('bot_blocked') else ''}")
    rows = [[("➕ Начислить", f"god_ua_add_{uid}"), ("➖ Списать", f"god_ua_sub_{uid}")],
            [("💎 VIP выдать", f"god_ua_vip_{uid}"), ("❌ VIP снять", f"god_ua_unvip_{uid}")],
            [("🔥 Серия +", f"god_ua_stadd_{uid}"), ("🔥 Серия −", f"god_ua_stsub_{uid}")],
            [("🔓 Разблокировать" if blk else "🚫 Заблокировать", f"god_ua_blk_{uid}"),
             ("🎮 Игры", f"god_gban_{uid}")],
            [("🧾 NC", f"god_ua_hist_{uid}"), ("💳 Платежи", f"god_ua_pay_{uid}"),
             ("👥 Рефералы", f"god_ua_refs_{uid}")],
            [("🏷 Звание", f"god_ua_title_{uid}"), ("✉️ От бота", f"god_ua_dm_{uid}")],
            [("🎩 От админа", f"god_ua_dma_{uid}")],
            back_row("god_users")]
    return text, kb(rows)


@router.callback_query(F.data == "god_users")
async def users_home(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.search)
    await callback.answer()
    await safe_edit(callback.message,
                    "👥 <b>Пользователи</b>\n\nОтправь Telegram ID или @username пользователя.",
                    kb([back_row()]))


@router.message(S.search, F.text)
async def users_search(message: Message, state: FSMContext):
    u = find_user(message.text)
    if not u:
        await message.answer("😕 Не найден. Проверь ID/username (бот знает только тех, кто его запускал).")
        return
    await state.clear()
    text, markup = card(u["user_id"])
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.regexp(r"^god_u_\d+$"))
async def open_card(callback: CallbackQuery):
    text, markup = card(int(callback.data.rsplit("_", 1)[1]))
    await callback.answer()
    if text:
        await safe_edit(callback.message, text, markup)


# ---------- NC ----------

@router.callback_query(F.data.regexp(r"^god_ua_(add|sub)_\d+$"))
async def nc_start(callback: CallbackQuery, state: FSMContext):
    _, _, op, uid = callback.data.split("_")
    await state.set_state(S.amount)
    await state.update_data(op=op, uid=int(uid))
    await callback.answer()
    await callback.message.answer(
        f"{'➕ Начисление' if op == 'add' else '➖ Списание'} для <code>{uid}</code>.\n"
        "Отправь сумму и (необязательно) причину: <code>100 за конкурс</code>\n/cancel — отмена")


@router.message(S.amount, F.text)
async def nc_amount(message: Message, state: FSMContext):
    parts = message.text.strip().split(maxsplit=1)
    if not parts or not parts[0].isdigit() or not 0 < int(parts[0]) <= 10**7:
        await message.answer("⚠️ Нужна положительная сумма, например <code>50</code>.")
        return
    d = await state.get_data()
    amount = int(parts[0])
    reason = parts[1][:100] if len(parts) > 1 else "Решение администратора"
    await state.update_data(amount=amount, reason=reason)
    u = get_user(d["uid"])
    sign = "+" if d["op"] == "add" else "−"
    await message.answer(
        f"Подтверди: <b>{sign}{amount} NC</b> пользователю <code>{d['uid']}</code> "
        f"(сейчас {u['coins']} NC).\nПричина: {esc(reason)}",
        reply_markup=confirm_kb("god_uc_yes"))


@router.callback_query(F.data == "god_uc_yes", S.amount)
async def nc_confirm(callback: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    amount = d["amount"] if d["op"] == "add" else -d["amount"]
    try:
        bal = change_coins(d["uid"], amount, f"Админ: {d['reason']}", callback.from_user.id)
    except InsufficientFunds:
        audit(callback, "nc_change", f"user:{d['uid']}", f"{amount}", "недостаточно NC")
        await callback.answer("Недостаточно NC для списания.", show_alert=True)
        return
    audit(callback, "nc_change", f"user:{d['uid']}", f"{amount:+d}; {d['reason']}")
    await callback.answer("Готово")
    await safe_edit(callback.message, f"✅ Баланс: <b>{bal} NC</b> ({amount:+d})")
    await botpool.notify_user(d["uid"], f"🪙 Баланс изменён администратором: <b>{amount:+d} NC</b>.\n"
                              f"Причина: {esc(d['reason'])}")


# ---------- блокировка ----------

@router.callback_query(F.data.regexp(r"^god_ua_blk_\d+$"))
async def block_ask(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    if uid in ADMIN_IDS:
        audit(callback, "block", f"user:{uid}", "", "запрещено: администратор")
        await callback.answer("Нельзя блокировать администратора.", show_alert=True)
        return
    blocked = bool(get_block_info(uid))
    await callback.answer()
    await callback.message.answer(
        f"{'Разблокировать' if blocked else 'Заблокировать'} пользователя <code>{uid}</code>?",
        reply_markup=confirm_kb(f"god_ub_{uid}", f"god_u_{uid}"))


@router.callback_query(F.data.regexp(r"^god_ub_\d+$"))
async def block_do(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    if get_block_info(uid):
        unblock_user(uid, callback.from_user.id)
        audit(callback, "unblock", f"user:{uid}")
        msg = "🔓 Разблокирован."
    else:
        if not block_user(uid, callback.from_user.id):
            await callback.answer("Нельзя блокировать администратора.", show_alert=True)
            return
        audit(callback, "block", f"user:{uid}")
        msg = "🚫 Заблокирован."
    await callback.answer(msg, show_alert=True)
    text, markup = card(uid)
    await safe_edit(callback.message, text, markup)


# ---------- VIP ----------

@router.callback_query(F.data.regexp(r"^god_ua_vip_\d+$"))
async def vip_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.vip_days)
    await state.update_data(uid=int(callback.data.rsplit("_", 1)[1]))
    await callback.answer()
    await callback.message.answer("На сколько дней выдать VIP? Отправь число (1–3650). /cancel — отмена")


@router.message(S.vip_days, F.text)
async def vip_days(message: Message, state: FSMContext):
    t = message.text.strip()
    if not t.isdigit() or not 1 <= int(t) <= 3650:
        await message.answer("⚠️ Число от 1 до 3650.")
        return
    uid = (await state.get_data())["uid"]
    await state.update_data(days=int(t))
    await message.answer(f"Выдать VIP на <b>{t} дн.</b> пользователю <code>{uid}</code>?",
                         reply_markup=confirm_kb("god_uv_yes"))


@router.callback_query(F.data == "god_uv_yes", S.vip_days)
async def vip_confirm(callback: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    until = vip_grant(d["uid"], d["days"], "admin", callback.from_user.id)
    audit(callback, "vip_grant", f"user:{d['uid']}", f"{d['days']} дн.")
    await callback.answer("Готово")
    await safe_edit(callback.message, f"✅ VIP до {fmt_dt(until)}")
    await botpool.notify_user(d["uid"], f"💎 Тебе выдан VIP на {d['days']} дн.!")


@router.callback_query(F.data.regexp(r"^god_ua_unvip_\d+$"))
async def unvip_ask(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    await callback.answer()
    await callback.message.answer(f"Снять VIP у <code>{uid}</code>?",
                                  reply_markup=confirm_kb(f"god_uu_{uid}", f"god_u_{uid}"))


@router.callback_query(F.data.regexp(r"^god_uu_\d+$"))
async def unvip_do(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    vip_revoke(uid)
    audit(callback, "vip_revoke", f"user:{uid}")
    await callback.answer("VIP снят", show_alert=True)
    text, markup = card(uid)
    await safe_edit(callback.message, text, markup)


# ---------- звание ----------

@router.callback_query(F.data.regexp(r"^god_ua_title_\d+$"))
async def title_start(callback: CallbackQuery, state: FSMContext):
    uid = int(callback.data.rsplit("_", 1)[1])
    await state.set_state(S.title_text)
    await state.update_data(uid=uid)
    await callback.answer()
    await callback.message.answer(
        f"🏷 Звание для <code>{uid}</code>.\n"
        f"Сейчас: {esc(get_user_title(uid) or '—')}\n\n"
        "Отправь текст (до 32 символов) — он появится в профиле вместо «Новичок». "
        "Отправь <code>-</code>, чтобы убрать.\n/cancel — отмена")


@router.message(S.title_text, F.text)
async def title_save(message: Message, state: FSMContext):
    d = await state.get_data()
    uid = d["uid"]
    raw = message.text.strip()
    if raw.lower() in ("/cancel",):
        await state.clear()
        return await message.answer("Отменено.")
    new_title = set_user_title(uid, "" if raw == "-" else raw[:32], by=message.from_user.id)
    await state.clear()
    audit(message, "user_title", f"user:{uid}", new_title or "снято")
    await message.answer(f"✅ Звание: <b>{esc(new_title) or '—'}</b>")
    if new_title:
        try:
            await botpool.notify_user(uid, f"🏷 Тебе выдано звание: <b>{esc(new_title)}</b>")
        except Exception:
            pass


# ---------- серия ----------

@router.callback_query(F.data.regexp(r"^god_ua_(stadd|stsub)_\d+$"))
async def streak_start(callback: CallbackQuery, state: FSMContext):
    _, _, op, uid = callback.data.split("_")
    await state.set_state(S.streak_days)
    await state.update_data(uid=int(uid), sop=op)
    await callback.answer()
    await callback.message.answer(
        ("Сколько дней <b>прибавить</b> к серии? " if op == "stadd" else "Сколько дней <b>убрать</b> из серии? ") +
        "Отправь число (1–365). /cancel — отмена")


@router.message(S.streak_days, F.text)
async def streak_amount(message: Message, state: FSMContext):
    t = message.text.strip()
    if not t.isdigit() or not 1 <= int(t) <= 365:
        await message.answer("⚠️ Число от 1 до 365.")
        return
    d = await state.get_data()
    uid = d["uid"]
    from database import streaks
    now = streaks.info(uid)["streak"]
    delta = int(t) if d["sop"] == "stadd" else -int(t)
    after = max(0, now + delta)
    await state.update_data(days=int(t))
    await message.answer(
        f"{'Прибавить' if delta > 0 else 'Убрать'} <b>{t} дн.</b> пользователю <code>{uid}</code>?\n"
        f"Серия: {now} → <b>{after}</b> дн.",
        reply_markup=confirm_kb("god_us_yes"))


@router.callback_query(F.data == "god_us_yes", S.streak_days)
async def streak_confirm(callback: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    uid = d["uid"]
    delta = d["days"] if d["sop"] == "stadd" else -d["days"]
    from database import streaks
    new = streaks.adjust(uid, delta)
    audit(callback, "streak_adjust", f"user:{uid}", f"{delta:+d} дн. → {new}")
    await callback.answer("Готово")
    await botpool.notify_user(uid, f"🔥 Твоя серия изменена администратором: <b>{delta:+d} дн.</b>\n"
                                   f"Сейчас серия: <b>{new}</b> дн.")
    text, markup = card(uid)
    await safe_edit(callback.message, text, markup)


# ---------- история и рефералы ----------

@router.callback_query(F.data.regexp(r"^god_ua_hist_\d+$"))
async def hist(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    rows = get_economy_history(uid, 20)
    await callback.answer()
    await callback.message.answer(
        f"🧾 <b>Операции {uid}</b>\n\n" + ("\n".join(
            f"{r['created_at'][5:16]} · <b>{r['amount']:+d}</b> → {r['balance_after']} · "
            f"{esc(r['kind'] or '?')}: {esc((r['reason'] or '')[:45])}" for r in rows) or "Пусто."))


@router.callback_query(F.data.regexp(r"^god_ua_pay_\d+$"))
async def payments(callback: CallbackQuery):
    """История денег: звёзды (Nexora Pay) и крипта (USDT) — отдельно от NC."""
    uid = int(callback.data.rsplit("_", 1)[1])
    from database import paydb
    try:
        stars = paydb.list_payments(uid, limit=10)
    except Exception as error:
        stars = []
        print(f"[NEXORA] платежи {uid}: {error}")
    try:
        from services import crypto_pay
        crypto = crypto_pay.user_invoices(uid, 10)
    except Exception as error:
        crypto = []
        print(f"[NEXORA] крипто-счета {uid}: {error}")
    lines = []
    for r in stars:
        when = (r.get("created_at") or "")[5:16]
        kind = {"nc": "монеты", "vip": "VIP", "support": "поддержка"}.get(r.get("kind"), r.get("kind") or "—")
        lines.append(f"⭐ {when} · <b>{r['amount']}</b> ⭐ · {kind} · {r.get('status') or '—'}")
    for r in crypto:
        when = (r.get("created_at") or "")[5:16]
        kind = {"nc": "монеты", "vip": "VIP", "support": "поддержка"}.get(r.get("kind"), r.get("kind") or "—")
        lines.append(f"💎 {when} · <b>{r.get('usd')}</b> {r.get('asset') or 'USDT'} · {kind} · {r.get('status')}")
    if not lines:
        lines = ["Платежей нет."]
    await callback.answer()
    await callback.message.answer(
        f"💳 <b>Платежи {uid}</b>\n\n" + "\n".join(lines) +
        "\n\n<i>Только реальные оплаты. Начисления NC — в «🧾 NC».</i>")


@router.callback_query(F.data.regexp(r"^god_ua_refs_\d+$"))
async def refs(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    o = referral_overview(uid)
    rows = list_referred(uid, 15)
    await callback.answer()
    await callback.message.answer(
        f"👥 <b>Рефералы {uid}</b>\nВсего {o['total']}, активных {o['active']}; "
        f"просмотров: 📸 {o['photos']} 🎬 {o['videos']}; NC: рег. {o['reg_nc']} + акт. {o['act_nc']}\n\n"
        + "\n".join(f"• {esc(r['first_name'] or r['username'] or '—')} — 📸{r['photos_viewed']} "
                    f"🎬{r['videos_viewed']} (+{r['reg_reward'] + r['activity_reward']} NC)" for r in rows))
