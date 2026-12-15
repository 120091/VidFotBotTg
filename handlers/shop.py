"""VIP, покупка NC и поддержка проекта. Оплата — в боте Nexora Pay."""
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import PAY_BOT_USERNAME
from database.content import free_views_status
from database.db import conn_ctx, get_setting, vip_info
from database.shop import get_package, list_packages
from database.social import get_user_rank
from handlers.common import fmt_dt, kb, menu_btn
from services.i18n import t

router = Router()


def pay_link(payload):
    """Ссылка в Nexora Pay. Из зеркала добавляем метку _m<ID зеркала>: по ней владельцу зеркала
    начисляется доля именно с этой оплаты."""
    from services import botpool as _bp
    cur = _bp.CURRENT_BOT.get()
    if cur is not None and cur != _bp.PRIMARY_ID:
        payload = f"{payload}_m{cur}"
    return f"https://t.me/{PAY_BOT_USERNAME}?start={payload}"


def _usd(value):
    """Цена в USDT: у «навсегда» своя, остальным — по курсу крипты."""
    from services import crypto_pay
    if isinstance(value, dict):
        return float(value.get("usd") or crypto_pay.usd_for_stars(value["stars"]))
    return crypto_pay.usd_for_stars(int(value))


def vip_status_text(lang, info):
    """«VIP активен до …», «VIP навсегда» или «VIP не активен»."""
    from services import plans
    if info["active"] and plans.is_lifetime_dt(info["until"]):
        return t(lang, "vip_status_life")
    return t(lang, "vip_status_on", until=fmt_dt(info["until"])) if info["active"] \
        else t(lang, "vip_status_off")


async def send_buy_page(message, uid, lang):
    from database.db import get_balance
    if not get_setting("purchases_enabled"):
        await message.answer(t(lang, "buy_off"))
        return
    rows = [[(t(lang, "btn_pkg", nc=p["nc"], stars=p["stars"]), pay_link(f"pkg_{p['id']}"))]
            for p in list_packages(True)]
    await message.answer(t(lang, "buy_page", balance=get_balance(uid)),
                         reply_markup=kb(rows) if rows else None)


def fmt_stars(n):
    """«6 666» — крупные цены читаются легче."""
    return f"{int(n):,}".replace(",", " ")


def money(user_id, lang, coins=None):
    """Строка баланса: у владельцев и админов вместо суммы — их роль."""
    from database.db import get_balance
    from handlers.common import role_badge
    role = role_badge(user_id)
    if role:
        return "∞", role
    return (get_balance(user_id) if coins is None else coins), ""


def shop_view(uid, lang):
    info = vip_info(uid)
    vip = vip_status_text(lang, info)
    balance, role = money(uid, lang)
    balance_line = role or f"🪙 Баланс: <b>{balance} NC</b>"
    rows = []
    if get_setting("purchases_enabled"):
        rows.append([(t(lang, "btn_shop_nc"), "shop_nc")])
        rows.append([("💎 VIP", "shop_vip")])
    from services.features import is_on
    if is_on("donate"):      # «Поддержать проект» теперь живёт в магазине, а не на нижней панели
        rows.append([(t(lang, "btn_shop_donate"), pay_link("donate"))])
    return t(lang, "shop_page", balance=balance, balance_line=balance_line, vip=vip, role=role), kb(rows)


@router.message(menu_btn("btn_shop"))
@router.message(menu_btn("btn_buy"))
async def shop(message: Message, lang: str, state):
    await state.clear()
    text, markup = shop_view(message.from_user.id, lang)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "shop_nc")
async def shop_nc(callback: CallbackQuery, lang: str):
    from database.db import get_balance
    from handlers.common import safe_edit
    await callback.answer()
    if not get_setting("purchases_enabled"):
        await callback.message.answer(t(lang, "buy_off"))
        return
    pk = list_packages(True)
    rows = [[(f"🪙 {p['nc']} NC · {p['stars']} ⭐ / {_usd(p['stars']):.2f} USDT", f"pk_{p['id']}")]
            for p in pk]
    if pk and int(get_setting("nc_custom_enabled") or 0):
        rows.append([("✏️ Своя сумма NC", "shop_nc_custom")])
    rows.append([(t(lang, "btn_back"), "shop_home")])
    balance, _role = money(callback.from_user.id, lang)
    await safe_edit(callback.message, t(lang, "shop_nc_page", balance=balance)
                    if pk else t(lang, "shop_nc_empty"), kb(rows))


@router.callback_query(F.data == "shop_home")
async def shop_home(callback: CallbackQuery, lang: str):
    from handlers.common import safe_edit
    await callback.answer()
    text, markup = shop_view(callback.from_user.id, lang)
    await safe_edit(callback.message, text, markup)


@router.message(menu_btn("btn_donate"))
async def donate(message: Message, lang: str, state):
    await state.clear()
    n = int(get_setting("donation_nc_per_star"))
    from database.donations import list_presets
    lo, hi = int(get_setting("donation_min")), int(get_setting("donation_max"))
    rows = [[(f"{p['stars']}⭐ → {p['nc']} NC", pay_link(f"don_{p['stars']}"))]
            for p in list_presets(active_only=True) if lo <= p["stars"] <= hi]
    rows.append([(t(lang, "btn_open_pay"), pay_link("donate"))])
    await message.answer(
        t(lang, "donate_page", bonus=t(lang, "donate_bonus", n=n) if n > 0
          else t(lang, "donate_no_bonus")),
        reply_markup=kb(rows))


@router.message(menu_btn("btn_vip"))
async def vip(message: Message, lang: str, state):
    await state.clear()
    text, markup = vip_view(message.from_user.id, lang)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "shop_vip")
async def shop_vip(callback: CallbackQuery, lang: str):
    from handlers.common import safe_edit
    await callback.answer()
    text, markup = vip_view(callback.from_user.id, lang)
    await safe_edit(callback.message, text, markup)


def vip_view(uid, lang):
    """Тарифы VIP: неделя/1/3/6/12 мес. и «навсегда», каждая — звёздами или криптой."""
    from services import crypto_pay, plans
    info = vip_info(uid)
    status = vip_status_text(lang, info)
    top = ""
    if get_setting("top_vip_enabled"):
        top = t(lang, "vip_top_note", n=get_setting("top_vip_count"),
                period=t(lang, "period_month" if get_setting("top_vip_period") == "month"
                         else "period_week").lower(), days=get_setting("top_vip_days"))
    names = plans.NAMES.get(lang, plans.NAMES["ru"])
    crypto = crypto_pay.enabled()
    ps = plans.plans()
    price_list = "\n".join(
        f"• {names[p['key']]} — <b>{fmt_stars(p['stars'])} ⭐</b> / {_usd(p):g} USDT"
        + (f" <i>-{p['off']}%</i>" if p["off"] else "") for p in ps)
    rows = []
    if get_setting("purchases_enabled"):
        for p in ps:
            label = (f"💎 {names[p['key']]} · {fmt_stars(p['stars'])} ⭐ / {_usd(p):g} USDT"
                     if crypto else f"💎 {names[p['key']]} · {fmt_stars(p['stars'])} ⭐")
            rows.append([(label, f"vpk_{p['days']}")])
    if info["active"]:
        rows.append([(t(lang, "btn_vip_stats"), "vip_stats")])
    rows.append([("« Назад", "shop_home")])
    text = (t(lang, "vip_page", status=status, free=get_setting("vip_free_photos_day"),
              mc=f"{float(get_setting('vip_mult_content')):g}",
              mr=f"{float(get_setting('vip_mult_referral')):g}",
              ma=f"{float(get_setting('vip_mult_activity')):g}",
              stars=int(get_setting("vip_price_stars")), days=get_setting("vip_days"), top=top)
            + "\n\n" + price_list
            + "\n\n<i>VIP «Навсегда» действует, пока ты соблюдаешь правила бота: без спама, "
              "обмана и попыток взлома. При их нарушении владелец может снять статус.</i>")
    return text, (kb(rows) if rows else None)


@router.callback_query(F.data == "vip_stats")
async def vip_stats(callback: CallbackQuery, lang: str):
    uid = callback.from_user.id
    if not vip_info(uid)["active"]:
        await callback.answer(t(lang, "vip_only"), show_alert=True)
        return
    with conn_ctx() as c:
        r = c.execute("""
            SELECT COALESCE(SUM(CASE WHEN amount > 0 THEN amount END), 0) AS earned,
                   COALESCE(SUM(CASE WHEN amount < 0 THEN -amount END), 0) AS spent,
                   COALESCE(SUM(CASE WHEN kind IN ('referral','referral_activity')
                                     THEN amount END), 0) AS refs
            FROM economy_transactions WHERE user_id = ?""", (uid,)).fetchone()
    fv = free_views_status(uid)
    rank, total = get_user_rank(uid, "content", "all")
    await callback.answer()
    await callback.message.answer(t(
        lang, "vip_stats", earned=r["earned"], spent=r["spent"], refs=r["refs"],
        fp=fv["photos_left"], fv=fv["videos_left"], rank=f"{rank} ({total})" if rank else "—"))


# ---------- оплата криптой (USDT) прямо в основном боте ----------
# Деньги приходят владельцу бота/зеркала (кошелёк CryptoBot владельца), товар выдаётся
# тем же кодом, что и в Nexora Pay: shop.fulfill по счёту Crypto Pay.


class NCBuy(StatesGroup):
    amount = State()


def _crypto_on():
    from services import crypto_pay
    return bool(crypto_pay.enabled())


def nc_rate():
    """Сколько NC за 1 ⭐ по текущим пакетам — чтобы считать свою сумму честно."""
    pk = list_packages(True)
    nc = sum(int(p["nc"]) for p in pk)
    st = sum(int(p["stars"]) for p in pk)
    return (nc / st) if st else 2.5


def stars_for_nc(nc):
    return max(1, round(int(nc) / nc_rate()))


def usd_for_nc(nc):
    from services import crypto_pay
    return crypto_pay.usd_for_stars(stars_for_nc(nc))


async def _crypto_invoice(message, uid, title, stars, *, kind="nc", nc=0, item_id=None, vip_days=0, usd_amount=None):
    from services import crypto_pay
    if not crypto_pay.enabled():
        await message.answer("💎 Оплата криптой сейчас недоступна — воспользуйся звёздами.")
        return
    usd = float(usd_amount) if usd_amount is not None else crypto_pay.usd_for_stars(stars)
    try:
        inv = await crypto_pay.create_invoice(uid, kind, item_id, nc, vip_days, stars, usd, title)
    except Exception as exc:                       # сеть/токен — показываем причину
        await message.answer(f"⚠️ Не удалось создать счёт: {type(exc).__name__}. Попробуй позже.")
        return
    await message.answer(
        "━━━━━━━━━━━━━━━━━━━━\n"
        "        💎 <b>ОПЛАТА USDT</b> 💎\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🧾 <b>{title}</b>\n"
        f"💰 К оплате: <b>{inv['usd']} {inv['asset']}</b>\n"
        f"≈ {stars} ⭐ по курсу\n\n"
        "<b>Как оплатить</b>\n"
        "1️⃣ Нажми <b>«💳 Оплатить»</b> — откроется @CryptoBot\n"
        "2️⃣ Выбери монету и подтверди перевод\n"
        "3️⃣ Вернись сюда и нажми <b>«🔄 Проверить оплату»</b>\n\n"
        "<i>⏳ Счёт действует 60 минут. Товар приходит автоматически — "
        "владельцу бота оплата видна сразу.</i>",
        reply_markup=kb([[(f"💳 Оплатить {inv['usd']} {inv['asset']}", inv["url"])],
                        [("🔄 Проверить оплату", f"mcchk_{inv['invoice_id']}")],
                        [("« Назад", "shop_home")]]))


@router.callback_query(F.data.startswith("pk_"))
async def pick_package(callback: CallbackQuery, lang: str):
    from services import crypto_pay
    uid = callback.from_user.id
    await callback.answer()
    try:
        pkg = get_package(int(callback.data[3:]))
    except (TypeError, ValueError):
        pkg = None
    if not pkg or not pkg["active"]:
        await callback.message.answer("Этот пакет больше недоступен.")
        return
    usd = crypto_pay.usd_for_stars(pkg["stars"])
    bonus = crypto_pay.bonus_nc(pkg["nc"]) if _crypto_on() else pkg["nc"]
    text = (f"🪙 <b>{pkg['nc']} NC</b>\n\n"
            f"⭐ Звёздами: <b>{pkg['stars']} ⭐</b>\n"
            f"💎 Криптой: <b>{usd:.2f} USDT</b>")
    if _crypto_on() and bonus > pkg["nc"]:
        text += f"\n<i>криптой начислим {bonus} NC</i>"
    rows = [[(f"⭐ Оплатить {pkg['stars']} ⭐", pay_link(f"pkg_{pkg['id']}"))]]
    if _crypto_on():
        rows.append([(f"💎 Оплатить {usd:.2f} USDT", f"cpay_{pkg['id']}")])
    rows.append([("« Назад", "shop_nc")])
    await callback.message.answer(text, reply_markup=kb(rows))


@router.callback_query(F.data.startswith("cpay_"))
async def crypto_package(callback: CallbackQuery, lang: str):
    from services import crypto_pay
    await callback.answer()
    try:
        pkg = get_package(int(callback.data[5:]))
    except (TypeError, ValueError):
        pkg = None
    if not pkg or not pkg["active"]:
        await callback.message.answer("Этот пакет больше недоступен.")
        return
    await _crypto_invoice(callback.message, callback.from_user.id,
                          f"{pkg['nc']} NC", pkg["stars"], nc=crypto_pay.bonus_nc(pkg["nc"]),
                          item_id=pkg["id"])


@router.callback_query(F.data == "shop_nc_custom")
async def nc_custom_start(callback: CallbackQuery, lang: str, state: FSMContext):
    await callback.answer()
    await state.set_state(NCBuy.amount)
    await callback.message.answer(
        "✏️ <b>Своя сумма</b>\n\nНапиши числом, сколько NC хочешь получить — например <code>666</code>.\n"
        f"Курс: 1 ⭐ ≈ {nc_rate():.1f} NC.")


@router.message(NCBuy.amount, F.text, ~F.text.startswith("/"))
async def nc_custom_amount(message: Message, lang: str, state: FSMContext):
    raw = (message.text or "").strip().replace(" ", "").replace(",", "")
    if not raw.isdigit() or not (1 <= int(raw) <= 1000000):
        await message.answer("Нужно целое число от 1 до 1 000 000 NC. Попробуй ещё раз.")
        return
    await state.clear()
    uid = message.from_user.id
    nc = int(raw)
    stars = stars_for_nc(nc)
    usd = usd_for_nc(nc)
    rows = [[(f"⭐ Оплатить {stars} ⭐", pay_link(f"ncc_{nc}"))]]
    if _crypto_on():
        rows.append([(f"💎 Оплатить {usd:.2f} USDT", f"cpn_{nc}")])
    rows.append([("« Назад", "shop_home")])
    await message.answer(
        f"🪙 <b>{nc} NC</b>\n\n⭐ Звёздами: <b>{stars} ⭐</b>\n💎 Криптой: <b>{usd:.2f} USDT</b>",
        reply_markup=kb(rows))


@router.callback_query(F.data.startswith("cpn_"))
async def crypto_custom(callback: CallbackQuery, lang: str):
    from services import crypto_pay
    await callback.answer()
    try:
        nc = int(callback.data[4:])
    except ValueError:
        return
    if not (1 <= nc <= 1000000):
        return
    await _crypto_invoice(callback.message, callback.from_user.id, f"{nc} NC", stars_for_nc(nc),
                          nc=crypto_pay.bonus_nc(nc))


@router.callback_query(F.data.startswith("vpk_"))
async def vip_choose(callback: CallbackQuery, lang: str):
    """Один тариф → выбор: звёзды через Nexora Pay или USDT здесь же."""
    from services import crypto_pay, plans
    await callback.answer()
    try:
        plan = plans.by_days(int(callback.data[4:]))
    except ValueError:
        plan = None
    if not plan:
        await callback.message.answer("Тариф временно недоступен.")
        return
    name = plans.NAMES.get(lang, plans.NAMES["ru"])[plan["key"]]
    if plans.is_lifetime(plan):
        usd = _usd(plan)
        text = (f"💎 <b>VIP навсегда 🔥</b>\n\n"
                f"⭐ <b>{fmt_stars(plan['stars'])} ⭐</b> — оплата звёздами через Nexora Pay\n"
                f"💎 <b>{usd:g} USDT</b> — оплата криптой прямо здесь\n\n"
                "Выбери способ оплаты:")
        rows = [[(f"⭐ Оплатить {fmt_stars(plan['stars'])} ⭐", pay_link(f"vp_{plan['days']}"))]]
        if crypto_pay.enabled():
            rows.append([(f"💎 Оплатить {usd:g} USDT", f"cvp_{plan['days']}")])
        rows.append([("« Назад", "shop_vip")])
        await callback.message.answer(text, reply_markup=kb(rows))
        return
    bonus = f" +{plan['bonus']} дн." if plan.get("bonus") else ""
    usd = _usd(plan)
    text = (f"💎 <b>VIP {name}</b>{bonus}\n\n"
            f"⭐ <b>{fmt_stars(plan['stars'])} ⭐</b> — звёздами через Nexora Pay\n"
            + (f"💎 <b>{usd:g} USDT</b> — криптой прямо здесь\n" if crypto_pay.enabled() else "")
            + "\n<i>Выбери способ оплаты:</i>")
    rows = [[(f"⭐ Оплатить {fmt_stars(plan['stars'])} ⭐", pay_link(f"vp_{plan['days']}"))]]
    if crypto_pay.enabled():
        rows.append([(f"💎 Оплатить {usd:g} USDT", f"cvp_{plan['days']}")])
    rows.append([("« Назад", "shop_vip")])
    await callback.message.answer(text, reply_markup=kb(rows))


@router.callback_query(F.data.startswith("cvp_"))
async def crypto_vip_plan(callback: CallbackQuery, lang: str):
    from services import crypto_pay, plans
    await callback.answer()
    try:
        plan = plans.by_days(int(callback.data[4:]))
    except ValueError:
        plan = None
    if not plan:
        await callback.message.answer("Тариф временно недоступен.")
        return
    title = "💎 VIP навсегда" if plans.is_lifetime(plan) else f"💎 VIP {plan['days']} дн."
    await _crypto_invoice(callback.message, callback.from_user.id, title, plan["stars"],
                          kind="vip", vip_days=plan["days"],
                          usd_amount=plan.get("usd") if plans.is_lifetime(plan) else None)


@router.callback_query(F.data == "cvip")
async def crypto_vip(callback: CallbackQuery, lang: str):
    from services import crypto_pay, plans
    await callback.answer()
    plan = plans.by_days(int(get_setting("vip_days") or 30)) or plans.by_days(30)
    if not plan:
        await callback.message.answer("Тариф временно недоступен.")
        return
    title = "💎 VIP навсегда" if plans.is_lifetime(plan) else f"💎 VIP {plan['days']} дн."
    await _crypto_invoice(callback.message, callback.from_user.id, title, plan["stars"],
                          kind="vip", vip_days=plan["days"])


@router.callback_query(F.data.startswith("mcchk_"))
async def crypto_check(callback: CallbackQuery, lang: str):
    from services import crypto_pay
    uid = callback.from_user.id
    inv_id = callback.data[6:]
    await callback.answer("Проверяю…")
    try:
        import pay_bot
        await crypto_pay.poll_once(pay_bot.crypto_paid, only=[inv_id])
    except Exception:
        pass
    row = crypto_pay.get_invoice(inv_id) or {}
    status = row.get("status")
    if status == "paid":
        await callback.message.answer("✅ Оплата получена — товар выдан, чек пришёл отдельным сообщением.")
    elif status == "expired":
        await callback.message.answer("⌛ Счёт истёк. Создай новый — цена та же.")
    else:
        await callback.message.answer("Оплату пока не вижу. Если только что оплатил — подожди минуту "
                                      "и нажми «Проверить оплату» ещё раз.")
