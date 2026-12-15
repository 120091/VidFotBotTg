"""NEXORA PAY — платёжный бот на Telegram Stars (XTR).

Безопасность:
  * цена и состав товара перепроверяются на сервере в pre_checkout (по базе, не по клиенту);
  * платёж записывается с уникальным charge_id — повторное событие не начислит товар дважды;
  * выдача идемпотентна (уникальные (kind, ref) в леджере и vip_grants);
  * невыданные платежи подбираются заново при запуске и каждые 5 минут;
  * возвраты — только администраторы, командой /refund.
Токены читаются только из .env.
"""
import asyncio
import traceback

from aiogram import Bot, Dispatcher, F, BaseMiddleware
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from database.fsm_storage import DatabaseFSMStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

import config
from database import pay_apps, paydb, shop
from database.db import create_user, get_connection, get_setting, get_user, guess_lang, init_db, user_exists
from services import crypto_pay, plans
from services.stickers import send_sticker

if not config.PAY_BOT_TOKEN:
    raise RuntimeError("В файле .env нет PAY_BOT_TOKEN.")

from services.botpool import make_bot  # noqa: E402

bot = make_bot(config.PAY_BOT_TOKEN)
# Основной бот — только для уведомлений пользователю (без polling).
main_bot = make_bot(config.BOT_TOKEN) if config.BOT_TOKEN else None
dp = Dispatcher(storage=DatabaseFSMStorage(get_connection, table="pay_fsm_state"))


class SleepModeMiddleware(BaseMiddleware):
    """В режиме сна не отвечает обычным пользователям; события уже оплаченных счетов пропускает."""
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        is_paid = isinstance(event, Message) and bool(event.successful_payment)
        if (user and user.id not in config.ADMIN_IDS and user.id not in config.OWNER_IDS
                and not is_paid and int(get_setting("bot_sleep") or 0)):
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer()
                except Exception:
                    pass
            return
        return await handler(event, data)


dp.message.outer_middleware(SleepModeMiddleware())
dp.callback_query.outer_middleware(SleepModeMiddleware())


class Donate(StatesGroup):
    amount = State()
    crypto = State()


TX = {
    "ru": {
        "menu": "⭐ <b>Nexora Pay</b>\n\nОплата Telegram Stars. Выбери, что хочешь купить:",
        "b_nc": "🪙 Пополнить монеты", "b_vip": "💎 VIP", "b_don": "❤️ Поддержать проект", "b_hist": "🧾 Мои платежи",
        "b_shop": "🛒 Магазин",
        "shop_home": "🛒 <b>Магазин</b>\n\n🪙 Баланс: <b>{coins} NC</b>\n💎 VIP: {vip}\n\nВыбери раздел:",
        "vip_on": "активен до {until}", "vip_off": "не активен",
        "pick_pkg": "🪙 <b>Пакеты NC</b>\n\nКурс и состав задаёт администрация проекта.",
        "pkg_btn": "{nc} NC — {stars}⭐", "no_pkgs": "Пакетов пока нет.",
        "off": "Покупки временно отключены.",
        "inv_nc_t": "{nc} NC", "inv_nc_d": "Пополнение баланса NEXORA на {nc} NC",
        "inv_vip_t": "VIP на {days} дн.", "inv_vip_life_t": "VIP навсегда", "inv_vip_d": "VIP-статус NEXORA: бесплатные просмотры и повышенные награды",
        "inv_don_t": "Поддержка проекта", "inv_don_d": "Добровольное пожертвование на развитие NEXORA",
        "vip_text": "💎 <b>VIP</b> на {days} дн. — {stars}⭐\n\nПокупка продлевает срок, если VIP уже активен.",
        "buy": "Оплатить {stars}⭐",
        "vip_ext": "Покупка продлевает срок, если VIP уже активен. Чем длиннее тариф — тем выгоднее.",
        "don_text": "❤️ <b>Поддержать NEXORA</b>\n\nПожертвование добровольное. Выбери сумму или введи свою ({min}–{max}⭐).{bonus}",
        "don_bonus": "\nБонус: +{n} NC за каждую ⭐.", "don_custom": "✏️ Своя сумма",
        "don_ask": "Введи число Stars от {min} до {max}:", "don_bad": "⚠️ Введи целое число от {min} до {max}.",
        "bad_item": "Товар недоступен или цена изменилась. Открой магазин заново.",
        "paid_nc": "✅ Оплата прошла! Начислено <b>{nc} NC</b>. Спасибо!",
        "paid_vip": "✅ Оплата прошла! VIP активен до <b>{until}</b>.",
        "paid_don": "❤️ Спасибо за поддержку NEXORA!{bonus}", "paid_bonus": " Бонус: +{nc} NC.",
        "paid_fail": "⚠️ Оплата получена, но выдача не завершилась. Не беспокойся: она будет выполнена автоматически. "
                     "Если нет — напиши в поддержку, ID платежа: <code>{id}</code>",
        "hist": "🧾 <b>Твои платежи</b>\n\n{rows}", "hist_empty": "Платежей пока нет.",
        "refunded": "↩️ Платёж <code>{id}</code> возвращён. Stars вернулись на твой счёт.",
        "back": "⬅️ Меню",
    },
    "en": {
        "menu": "⭐ <b>Nexora Pay</b>\n\nPay with Telegram Stars. Choose what to buy:",
        "b_nc": "🪙 Top up coins", "b_vip": "💎 VIP", "b_don": "❤️ Support the project", "b_hist": "🧾 My payments",
        "b_shop": "🛒 Shop",
        "shop_home": "🛒 <b>Shop</b>\n\n🪙 Balance: <b>{coins} NC</b>\n💎 VIP: {vip}\n\nChoose a section:",
        "vip_on": "active until {until}", "vip_off": "not active",
        "pick_pkg": "🪙 <b>NC packages</b>\n\nRates are set by the project team.",
        "pkg_btn": "{nc} NC — {stars}⭐", "no_pkgs": "No packages yet.",
        "off": "Purchases are temporarily disabled.",
        "inv_nc_t": "{nc} NC", "inv_nc_d": "Top up your NEXORA balance with {nc} NC",
        "inv_vip_t": "VIP for {days} days", "inv_vip_life_t": "Lifetime VIP", "inv_vip_d": "NEXORA VIP: free views and boosted rewards",
        "inv_don_t": "Support the project", "inv_don_d": "Voluntary donation to help NEXORA grow",
        "vip_text": "💎 <b>VIP</b> for {days} days — {stars}⭐\n\nBuying extends your term if VIP is already active.",
        "buy": "Pay {stars}⭐",
        "vip_ext": "Buying extends your term if VIP is active. Longer plans are cheaper per day.",
        "don_text": "❤️ <b>Support NEXORA</b>\n\nDonations are voluntary. Pick an amount or enter your own ({min}–{max}⭐).{bonus}",
        "don_bonus": "\nBonus: +{n} NC per ⭐.", "don_custom": "✏️ Custom amount",
        "don_ask": "Enter a number of Stars from {min} to {max}:", "don_bad": "⚠️ Enter a whole number from {min} to {max}.",
        "bad_item": "This item is unavailable or its price changed. Please reopen the shop.",
        "paid_nc": "✅ Payment received! <b>{nc} NC</b> added. Thank you!",
        "paid_vip": "✅ Payment received! VIP is active until <b>{until}</b>.",
        "paid_don": "❤️ Thank you for supporting NEXORA!{bonus}", "paid_bonus": " Bonus: +{nc} NC.",
        "paid_fail": "⚠️ Payment received but delivery did not finish. It will complete automatically. "
                     "If not, contact support with payment ID: <code>{id}</code>",
        "hist": "🧾 <b>Your payments</b>\n\n{rows}", "hist_empty": "No payments yet.",
        "refunded": "↩️ Payment <code>{id}</code> was refunded. Stars returned to your account.",
        "back": "⬅️ Menu",
    },
}

CTX = {
    "ru": {
        "b_stars": "⭐ Звёздами", "b_crypto": "💎 USDT (крипта)",
        "what_nc": "Пополнение баланса: {nc} NC", "what_vip": "VIP на {days} дн.",
        "what_don": "Поддержка проекта",
        "pick_method": "{title}\n\n⭐ Звёздами — <b>{stars}⭐</b>\n💎 USDT — <b>${usd}</b>{bonus}\n\nКак хочешь оплатить?",
        "crypto_bonus": "\n🎁 Криптой +{pct}% монет",
        "crypto_made": "💎 <b>Счёт на ${usd} {asset}</b>\n{what}\n\nНажми «Оплатить», выбери монету в @CryptoBot и подтверди. "
                       "Как только оплата пройдёт, бот сам всё выдаст, ничего нажимать не нужно. Счёт действует 1 час.",
        "crypto_pay_btn": "💳 Оплатить", "crypto_check_btn": "🔄 Проверить оплату",
        "crypto_checking": "Оплату пока не вижу. Если уже оплатил, подожди минуту и нажми ещё раз.",
        "crypto_paid_ok": "✅ Оплата получена: ${usd} {asset}.",
        "crypto_err": "⚠️ Не удалось создать счёт в крипте. Попробуй позже или оплати звёздами.",
        "crypto_off": "Крипта пока не подключена.",
        "crypto_custom": "💎 Своя сумма в USDT",
        "paid_vip_gift": "🎁 Бонус: VIP на {hours} ч. уже активен — приятного просмотра!",
        "paid_vip_life": "💎 <b>VIP навсегда активирован.</b> Поздравляем — это максимальный уровень.",
        "inv_vip_life_t": "💎 VIP навсегда",
        "what_vip_life": "🎁 Что получаешь: VIP навсегда",
        "crypto_ask_usd": "Введи сумму в USDT от {min} до {max} (например 5 или 2.5):",
        "crypto_bad_usd": "⚠️ Введи число от {min} до {max}.",
        "vip_expired": "⌛ <b>У вас закончился VIP.</b>\nПродлить можно в разделе 💎 VIP. Монеты и всё остальное при этом сохраняются.",
    },
    "en": {
        "b_stars": "⭐ Stars", "b_crypto": "💎 USDT (crypto)",
        "what_nc": "Top-up: {nc} NC", "what_vip": "VIP for {days} days",
        "what_don": "Support the project",
        "pick_method": "{title}\n\n⭐ Stars — <b>{stars}⭐</b>\n💎 USDT — <b>${usd}</b>{bonus}\n\nHow would you like to pay?",
        "crypto_bonus": "\n🎁 Crypto +{pct}% coins",
        "crypto_made": "💎 <b>Invoice for ${usd} {asset}</b>\n{what}\n\nTap “Pay”, choose a coin in @CryptoBot and confirm. "
                       "Once the payment goes through, the bot delivers automatically. The invoice is valid for 1 hour.",
        "crypto_pay_btn": "💳 Pay", "crypto_check_btn": "🔄 Check payment",
        "crypto_checking": "I don't see the payment yet. If you've paid, wait a minute and tap again.",
        "crypto_paid_ok": "✅ Payment received: ${usd} {asset}.",
        "crypto_err": "⚠️ Could not create a crypto invoice. Try later or pay with Stars.",
        "crypto_off": "Crypto payments are not enabled yet.",
        "crypto_custom": "💎 Custom amount in USDT",
        "paid_vip_gift": "🎁 Bonus: VIP for {hours} h is active — enjoy!",
        "paid_vip_life": "💎 <b>Lifetime VIP activated.</b> Congratulations — top level.",
        "inv_vip_life_t": "💎 Lifetime VIP",
        "what_vip_life": "🎁 You get: lifetime VIP",
        "crypto_ask_usd": "Enter an amount in USDT from {min} to {max} (for example 5 or 2.5):",
        "crypto_bad_usd": "⚠️ Enter a number from {min} to {max}.",
        "vip_expired": "⌛ <b>Your VIP has expired.</b>\nYou can renew it in 💎 VIP. Your coins and everything else are kept.",
    },
}
for _l, _d in CTX.items():
    TX[_l].update(_d)


def lang_of(uid, tg_lang=None):
    u = get_user(uid) or {}
    code = u.get("lang") or guess_lang(tg_lang)
    return "ru" if code == "ru" else "en"


def tx(uid, key, **kw):
    lang = lang_of(uid)
    return TX[lang].get(key, TX["en"][key]).format(**kw)


def kbd(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d, pay=False) if not d.startswith("http")
         else InlineKeyboardButton(text=t, url=d) for t, d in row] for row in rows])


def menu_kb(uid):
    return kbd([[(tx(uid, "b_shop"), "m_shop")], [(tx(uid, "b_hist"), "m_hist")]])


def purchases_on():
    return bool(int(get_setting("purchases_enabled")))


def ensure_user(u):
    if not user_exists(u.id):
        create_user(u.id, u.username, u.first_name, guess_lang(u.language_code), None)


# ---------- счета ----------

async def send_nc_invoice(chat_id, uid, pkg):
    await bot.send_invoice(
        chat_id, title=tx(uid, "inv_nc_t", nc=pkg["nc"]), description=tx(uid, "inv_nc_d", nc=pkg["nc"]),
        payload=f"nc:{pkg['id']}:{pkg['nc']}:{pkg['stars']}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label=f"{pkg['nc']} NC", amount=int(pkg["stars"]))])


async def send_nc_custom_invoice(chat_id, uid, nc, stars):
    await bot.send_invoice(
        chat_id, title=tx(uid, "inv_nc_t", nc=nc), description=tx(uid, "inv_nc_d", nc=nc),
        payload=f"ncc:{nc}:{stars}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label=f"{nc} NC", amount=int(stars))])


async def send_vip_invoice(chat_id, uid, plan=None):
    from services import plans
    plan = plan or plans.by_days(30)
    days, stars = plan["days"], plan["stars"]
    life = plans.is_lifetime(plan)
    title = tx(uid, "inv_vip_life_t") if life else tx(uid, "inv_vip_t", days=days)
    label = "VIP навсегда" if life else f"VIP {days} дн."
    await bot.send_invoice(
        chat_id, title=title, description=tx(uid, "inv_vip_d"),
        payload=f"vip:{days}:{stars}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label=label, amount=stars)])


async def send_donate_invoice(chat_id, uid, stars):
    from database.donations import donation_nc
    nc = donation_nc(stars)
    desc = tx(uid, "inv_don_d") + (f"\nТы получишь: {nc} NC" if nc else "")
    await bot.send_invoice(
        chat_id, title=tx(uid, "inv_don_t"), description=desc[:255],
        payload=f"support:{stars}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label="NEXORA", amount=int(stars))])


def donate_limits():
    return int(get_setting("donation_min")), int(get_setting("donation_max"))


async def show_donate(target, uid):
    from database.donations import list_presets
    lo, hi = donate_limits()
    per = int(get_setting("donation_nc_per_star"))
    presets = [p for p in list_presets(active_only=True) if lo <= p["stars"] <= hi]
    rows = ([[(f"{p['stars']}⭐ → {p['nc']} NC", f"don_{p['stars']}")] for p in presets]) + \
           [[(tx(uid, "don_custom"), "don_custom")]]
    if crypto_pay.enabled():
        rows.append([(tx(uid, "crypto_custom"), "dnc_custom")])
    rows.append([(tx(uid, "back"), "m_home")])
    text = tx(uid, "don_text", min=lo, max=hi, bonus=tx(uid, "don_bonus", n=per) if per > 0 else "")
    await target.answer(text, reply_markup=kbd(rows))


# ---------- команды и меню ----------

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user)
    uid = message.from_user.id
    payload = ""
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1:
        payload = parts[1].strip()
    # метка зеркала: _m<ID>. Без метки — оплата из основного бота.
    import re as _re
    m = _re.search(r"_m(\d+)$", payload)
    source = int(m.group(1)) if m else None
    payload = payload[:m.start()] if m else payload
    paydb.set_source(uid, source)
    if payload and not purchases_on():
        await message.answer(tx(uid, "off"))
        return
    if payload.startswith("don_") and payload[4:].isdigit():
        lo, hi = donate_limits()
        stars = int(payload[4:])
        from database.donations import get_preset, list_presets
        preset_ok = any(p["stars"] == stars for p in list_presets(active_only=True))
        if lo <= stars <= hi and preset_ok:
            if crypto_pay.enabled():
                await send_picker(message, uid, tx(uid, "what_don"), stars,
                                  f"dns_{stars}", f"dnc_{stars}")
            else:
                await send_donate_invoice(message.chat.id, uid, stars)
            return
        await message.answer(tx(uid, "don_bad", min=lo, max=hi))
        return
    if payload.startswith("pkg_") and payload[4:].isdigit():
        pkg = shop.get_package(int(payload[4:]))
        if pkg and pkg["active"]:
            if crypto_pay.enabled():
                await send_picker(message, uid, tx(uid, "what_nc", nc=pkg["nc"]), pkg["stars"],
                                  f"bs_{pkg['id']}", f"cr_{pkg['id']}", bonus_nc_line=pkg["nc"])
            else:
                await send_nc_invoice(message.chat.id, uid, pkg)
            return
        await message.answer(tx(uid, "bad_item"))
    elif payload.startswith("ncc_") and payload[4:].isdigit():
        nc = int(payload[4:])
        pk = shop.list_packages(active_only=True)
        total_nc = sum(int(p["nc"]) for p in pk)
        total_st = sum(int(p["stars"]) for p in pk)
        rate = (total_nc / total_st) if total_st else 2.5
        stars = max(1, round(nc / rate))
        if 1 <= nc <= 1000000:
            if crypto_pay.enabled():
                await send_picker(message, uid, f"🪙 {nc} NC", stars,
                                  f"ncs_{nc}_{stars}", f"ncc2_{nc}_{stars}", bonus_nc_line=nc)
            else:
                await send_nc_custom_invoice(message.chat.id, uid, nc, stars)
            return
        await message.answer(tx(uid, "bad_item"))
    elif payload.startswith("app_"):
        _, _, rest = payload.partition("_")
        key, _, item_id = rest.partition("_")
        app, item = pay_apps.get_app(key), pay_apps.get_item(key, item_id)
        if app and app["active"] and item and item["active"]:
            await bot.send_invoice(
                message.chat.id, title=item["title"][:32], description=f"{app['title']}: {item['title']}"[:255],
                payload=f"app:{app['app_key']}:{item['item_id']}:{item['stars']}", provider_token="",
                currency="XTR", prices=[LabeledPrice(label=item["title"][:30], amount=int(item["stars"]))])
            return
        await message.answer(tx(uid, "bad_item"))
    elif payload.startswith("vp_") and payload[3:].isdigit():
        from services import plans as _plans
        plan = _plans.by_days(int(payload[3:]))
        if plan:
            if _plans.is_lifetime(plan) and crypto_pay.enabled():
                await send_picker(message, uid, tx(uid, "what_vip_life"), plan["stars"],
                                  f"bsv_{plan['days']}", f"crv_{plan['days']}",
                                  usd_override=plan.get("usd"))
            elif crypto_pay.enabled():
                await send_picker(message, uid, tx(uid, "what_vip", days=plan["days"]), plan["stars"],
                                  f"bsv_{plan['days']}", f"crv_{plan['days']}")
            else:
                await send_vip_invoice(message.chat.id, uid, plan)
            return
        await message.answer(tx(uid, "bad_item"))
    elif payload == "vip":
        from services import plans as _plans
        plan = _plans.by_days(int(get_setting("vip_days") or 30)) or _plans.by_days(30)
        if crypto_pay.enabled() and plan:
            await send_picker(message, uid, tx(uid, "what_vip", days=plan["days"]), plan["stars"],
                              f"bsv_{plan['days']}", f"crv_{plan['days']}")
        else:
            await send_vip_invoice(message.chat.id, uid, plan)
        return
    elif payload == "donate":
        await show_donate(message, uid)
        return
    await message.answer(tx(uid, "menu"), reply_markup=menu_kb(uid))


@dp.callback_query(F.data == "m_home")
async def m_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await callback.message.answer(tx(callback.from_user.id, "menu"), reply_markup=menu_kb(callback.from_user.id))


@dp.callback_query(F.data == "m_shop")
async def m_shop(callback: CallbackQuery):
    from database.db import get_user, vip_info
    uid = callback.from_user.id
    await callback.answer()
    info = vip_info(uid)
    vip = tx(uid, "vip_on", until=info["until"].strftime("%d.%m.%Y")) if info["active"] else tx(uid, "vip_off")
    rows = [[(tx(uid, "b_nc"), "m_nc")], [(tx(uid, "b_vip"), "m_vip")], [(tx(uid, "b_don"), "m_don")],
            [(tx(uid, "back"), "m_home")]]
    await callback.message.answer(tx(uid, "shop_home", coins=(get_user(uid) or {}).get("coins", 0), vip=vip),
                                  reply_markup=kbd(rows))


@dp.callback_query(F.data == "m_nc")
async def m_nc(callback: CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    if not purchases_on():
        await callback.message.answer(tx(uid, "off"))
        return
    pkgs = shop.list_packages(active_only=True)
    if not pkgs:
        await callback.message.answer(tx(uid, "no_pkgs"))
        return
    rows = [[(tx(uid, "pkg_btn", nc=p["nc"], stars=p["stars"]), f"buy_{p['id']}")] for p in pkgs]
    await callback.message.answer(tx(uid, "pick_pkg"), reply_markup=kbd(rows + [[(tx(uid, "back"), "m_home")]]))


@dp.callback_query(F.data.regexp(r"^buy_\d+$"))
async def buy_pkg(callback: CallbackQuery):
    uid = callback.from_user.id
    pkg = shop.get_package(int(callback.data[4:]))
    await callback.answer()
    if not purchases_on():
        await callback.message.answer(tx(uid, "off"))
    elif not pkg or not pkg["active"]:
        await callback.message.answer(tx(uid, "bad_item"))
    elif crypto_pay.enabled():
        await send_picker(callback.message, uid, tx(uid, "what_nc", nc=pkg["nc"]), pkg["stars"],
                          f"bs_{pkg['id']}", f"cr_{pkg['id']}", bonus_nc_line=pkg["nc"])
    else:
        await send_nc_invoice(callback.message.chat.id, uid, pkg)


@dp.callback_query(F.data.regexp(r"^bs_\d+$"))
async def buy_pkg_stars(callback: CallbackQuery):
    uid = callback.from_user.id
    pkg = shop.get_package(int(callback.data[3:]))
    await callback.answer()
    if not purchases_on() or not pkg or not pkg["active"]:
        await callback.message.answer(tx(uid, "bad_item"))
    else:
        await send_nc_invoice(callback.message.chat.id, uid, pkg)


@dp.callback_query(F.data.regexp(r"^cr_\d+$"))
async def buy_pkg_crypto(callback: CallbackQuery):
    uid = callback.from_user.id
    pkg = shop.get_package(int(callback.data[3:]))
    await callback.answer()
    if not purchases_on() or not pkg or not pkg["active"]:
        return await callback.message.answer(tx(uid, "bad_item"))
    await send_crypto(callback.message.chat.id, uid, "nc", pkg=pkg)


@dp.callback_query(F.data == "m_vip")
async def m_vip(callback: CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    if not purchases_on():
        await callback.message.answer(tx(uid, "off"))
        return
    from services import plans
    lang = lang_of(uid)          # было: угадывание по тексту кнопки «back» — всегда давало «ru»
    ps = plans.plans()
    lines = [f"• {plans.NAMES[lang][p['key']]}" + (f" (+{p['bonus']} дн.)" if p["bonus"] and lang == "ru"
             else f" (+{p['bonus']} d)" if p["bonus"] else "") + f" — {plans.price_line(p)}"
             + (f" <i>-{p['off']}%</i>" if p["off"] else "") for p in ps]
    rows = [[(f"💎 {plans.NAMES[lang][p['key']]} · {p['stars']}⭐", f"buy_vip_{p['days']}")] for p in ps]
    rows.append([(tx(uid, "back"), "m_home")])
    head = "💎 <b>VIP</b>\n\n" if lang == "ru" else "💎 <b>VIP</b>\n\n"
    await callback.message.answer(head + "\n".join(lines) + "\n\n" + tx(uid, "vip_ext"), reply_markup=kbd(rows))


@dp.callback_query(F.data.regexp(r"^buy_vip_\d+$"))
async def buy_vip_plan(callback: CallbackQuery):
    await callback.answer()
    uid = callback.from_user.id
    if not purchases_on():
        await callback.message.answer(tx(uid, "off"))
        return
    plan = plans.by_days(int(callback.data[8:]))
    if not plan:
        return
    if crypto_pay.enabled():
        life = plans.is_lifetime(plan)
        await send_picker(callback.message, uid,
                          tx(uid, "what_vip_life") if life else tx(uid, "what_vip", days=plan["days"]),
                          plan["stars"], f"bsv_{plan['days']}", f"crv_{plan['days']}",
                          usd_override=plan.get("usd") if life else None)
    else:
        await send_vip_invoice(callback.message.chat.id, uid, plan)


@dp.callback_query(F.data.regexp(r"^bsv_\d+$"))
async def buy_vip_stars(callback: CallbackQuery):
    await callback.answer()
    uid = callback.from_user.id
    plan = plans.by_days(int(callback.data[4:]))
    if purchases_on() and plan:
        await send_vip_invoice(callback.message.chat.id, uid, plan)


@dp.callback_query(F.data.regexp(r"^crv_\d+$"))
async def buy_vip_crypto(callback: CallbackQuery):
    await callback.answer()
    uid = callback.from_user.id
    plan = plans.by_days(int(callback.data[4:]))
    if purchases_on() and plan:
        await send_crypto(callback.message.chat.id, uid, "vip", plan=plan)


@dp.callback_query(F.data.regexp(r"^ncs_\d+_\d+$"))
async def buy_nc_custom_stars(callback: CallbackQuery):
    """Своя сумма NC → счёт в звёздах."""
    await callback.answer()
    _, nc, stars = callback.data.split("_")
    if purchases_on():
        await send_nc_custom_invoice(callback.message.chat.id, callback.from_user.id,
                                     int(nc), int(stars))


@dp.callback_query(F.data.regexp(r"^ncc2_\d+_\d+$"))
async def buy_nc_custom_crypto(callback: CallbackQuery):
    """Своя сумма NC → счёт в USDT (деньги владельцу)."""
    await callback.answer()
    uid = callback.from_user.id
    _, nc, stars = callback.data.split("_")
    nc, stars = int(nc), int(stars)
    if not (purchases_on() and crypto_pay.enabled()):
        return
    usd = crypto_pay.usd_for_stars(stars)
    bonus = crypto_pay.bonus_nc(nc)
    try:
        inv = await crypto_pay.create_invoice(uid, "nc_custom", None, bonus, 0, stars, usd,
                                              tx(uid, "inv_nc_t", nc=bonus))
    except Exception as e:
        traceback.print_exc()
        return await callback.message.answer(tx(uid, "crypto_err") + f"\n<i>{type(e).__name__}</i>")
    await callback.message.answer(
        tx(uid, "crypto_made", usd=inv["usd"], asset=inv["asset"], what=_what(uid, "nc", nc=bonus)),
        reply_markup=kbd([[(tx(uid, "crypto_pay_btn"), inv["url"])],
                          [(tx(uid, "crypto_check_btn"), f"cbchk_{inv['invoice_id']}")]]))


@dp.callback_query(F.data == "buy_vip")
async def buy_vip(callback: CallbackQuery):
    await callback.answer()
    uid = callback.from_user.id
    if not purchases_on():
        await callback.message.answer(tx(uid, "off"))
        return
    from services import plans as _plans
    plan = _plans.by_days(int(get_setting("vip_days") or 30)) or _plans.by_days(30)
    if crypto_pay.enabled() and plan:
        await send_picker(callback.message, uid, tx(uid, "what_vip", days=plan["days"]),
                          plan["stars"], f"bsv_{plan['days']}", f"crv_{plan['days']}")
        return
    await send_vip_invoice(callback.message.chat.id, uid, plan)


@dp.callback_query(F.data == "m_don")
async def m_don(callback: CallbackQuery):
    await callback.answer()
    if not purchases_on():
        await callback.message.answer(tx(callback.from_user.id, "off"))
        return
    await show_donate(callback.message, callback.from_user.id)


@dp.callback_query(F.data.regexp(r"^don_\d+$"))
async def don_preset(callback: CallbackQuery):
    uid = callback.from_user.id
    lo, hi = donate_limits()
    amount = int(callback.data[4:])
    await callback.answer()
    if purchases_on() and lo <= amount <= hi:
        if crypto_pay.enabled():
            await send_picker(callback.message, uid, tx(uid, "what_don"), amount,
                              f"dns_{amount}", f"dnc_{amount}")
        else:
            await send_donate_invoice(callback.message.chat.id, uid, amount)


@dp.callback_query(F.data.regexp(r"^dns_\d+$"))
async def don_preset_stars(callback: CallbackQuery):
    uid = callback.from_user.id
    lo, hi = donate_limits()
    amount = int(callback.data[4:])
    await callback.answer()
    if purchases_on() and lo <= amount <= hi:
        await send_donate_invoice(callback.message.chat.id, uid, amount)


@dp.callback_query(F.data.regexp(r"^dnc_\d+$"))
async def don_preset_crypto(callback: CallbackQuery):
    uid = callback.from_user.id
    lo, hi = donate_limits()
    amount = int(callback.data[4:])
    await callback.answer()
    if purchases_on() and lo <= amount <= hi:
        await send_crypto(callback.message.chat.id, uid, "support", stars=amount)


@dp.callback_query(F.data == "don_custom")
async def don_custom(callback: CallbackQuery, state: FSMContext):
    lo, hi = donate_limits()
    await state.set_state(Donate.amount)
    await callback.answer()
    await callback.message.answer(tx(callback.from_user.id, "don_ask", min=lo, max=hi))


@dp.message(Donate.amount, F.text)
async def don_amount(message: Message, state: FSMContext):
    uid = message.from_user.id
    lo, hi = donate_limits()
    txt = message.text.strip()
    if not txt.isdigit() or not (lo <= int(txt) <= hi):
        await message.answer(tx(uid, "don_bad", min=lo, max=hi))
        return
    await state.clear()
    await send_donate_invoice(message.chat.id, uid, int(txt))


@dp.callback_query(F.data == "dnc_custom")
async def don_custom_crypto(callback: CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    await callback.answer()
    if not crypto_pay.enabled():
        return await callback.message.answer(tx(uid, "crypto_off"))
    lo, hi = crypto_pay.usd_limits()
    await state.set_state(Donate.crypto)
    await callback.message.answer(tx(uid, "crypto_ask_usd", min=f"{lo:g}", max=f"{hi:g}"))


@dp.message(Donate.crypto, F.text)
async def don_crypto_amount(message: Message, state: FSMContext):
    uid = message.from_user.id
    lo, hi = crypto_pay.usd_limits()
    try:
        usd = round(float(message.text.strip().replace(",", ".")), 2)
    except ValueError:
        usd = -1
    if not (lo <= usd <= hi):
        await message.answer(tx(uid, "crypto_bad_usd", min=f"{lo:g}", max=f"{hi:g}"))
        return
    await state.clear()
    await send_crypto(message.chat.id, uid, "support", usd=usd)


@dp.callback_query(F.data.regexp(r"^cbchk_[0-9A-Za-z]+$"))
async def crypto_check(callback: CallbackQuery):
    uid = callback.from_user.id
    inv = callback.data[6:]
    try:
        paid = await crypto_pay.poll_once(crypto_paid, only=[inv])
    except Exception as e:
        traceback.print_exc()
        return await callback.answer(f"{type(e).__name__}", show_alert=True)
    if paid:
        await callback.answer()
    else:
        await callback.answer(tx(uid, "crypto_checking"), show_alert=True)


@dp.callback_query(F.data == "m_hist")
@dp.message(Command("history"))
async def history(event):
    uid = event.from_user.id
    msg = event.message if isinstance(event, CallbackQuery) else event
    if isinstance(event, CallbackQuery):
        await event.answer()
    pays = paydb.list_payments(user_id=uid, limit=10)
    if not pays:
        await msg.answer(tx(uid, "hist_empty"))
        return
    names = {"nc": "NC", "legacy": "NC", "vip": "VIP", "support": "❤️"}
    rows = "\n".join(f"{str(p['created_at'])[:16]} · {p['amount']}⭐ · {names.get(p['kind'], p['kind'])} · {p['status']}"
                     for p in pays)
    await msg.answer(tx(uid, "hist", rows=rows))


# ---------- проверка и оплата ----------

def parse_payload(payload):
    """Возвращает (kind, item_id, nc, vip_days, stars) или None."""
    try:
        p = payload.split(":")
        if p[0] == "ncc" and len(p) == 3:
            return "nc_custom", None, int(p[1]), 0, int(p[2])
        if p[0] == "nc" and len(p) == 4:
            return "nc", int(p[1]), int(p[2]), 0, int(p[3])
        if p[0] == "vip" and len(p) == 3:
            return "vip", None, 0, int(p[1]), int(p[2])
        if p[0] == "app" and len(p) == 4:
            return "app", f"{p[1]}:{p[2]}", 0, 0, int(p[3])
        if p[0] == "support" and len(p) == 2:
            return "support", None, 0, 0, int(p[1])
    except (ValueError, IndexError):
        pass
    return None


def validate_item(parsed, total):
    """Сверяет счёт с ТЕКУЩИМИ настройками из базы."""
    if not parsed or not purchases_on():
        return False
    kind, item_id, nc, days, stars = parsed
    if stars != total:
        return False
    if kind == "nc_custom":
        return 1 <= stars <= 1000000 and nc > 0
    if kind == "nc":
        pkg = shop.get_package(item_id)
        return bool(pkg and pkg["active"] and pkg["nc"] == nc and pkg["stars"] == stars)
    if kind == "vip":
        from services import plans
        plan = plans.by_days(days)
        return bool(plan and plan["stars"] == stars)
    if kind == "app":
        key, _, item_id = str(item_id).partition(":")
        app, item = pay_apps.get_app(key), pay_apps.get_item(key, item_id)
        return bool(app and app["active"] and item and item["active"] and item["stars"] == stars)
    lo, hi = donate_limits()
    return lo <= stars <= hi


@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    if (int(get_setting("bot_sleep") or 0)
            and q.from_user.id not in config.ADMIN_IDS and q.from_user.id not in config.OWNER_IDS):
        await q.answer(ok=False, error_message="NEXORA временно приостановлен.")
        return
    ok = q.currency == "XTR" and validate_item(parse_payload(q.invoice_payload), q.total_amount)
    if ok:
        await q.answer(ok=True)
    else:
        await q.answer(ok=False, error_message=tx(q.from_user.id, "bad_item")[:200])


async def deliver(payment):
    """Выдаёт товар по записи платежа; безопасно вызывать повторно."""
    charge = payment["charge_id"]
    try:
        res = shop.fulfill(payment)
    except Exception as e:
        paydb.set_status(charge, "received", f"{type(e).__name__}: {e}")
        traceback.print_exc()
        return None
    # Платёж для стороннего приложения: событие ставим в очередь ЗДЕСЬ, а не только
    # в paid(), чтобы оно не терялось при сбое между выдачей и постановкой в очередь
    # (и создавалось при докрутке через replay_loop). Повторная вставка безопасна:
    # UNIQUE(charge_id, event) в app_events.
    if payment.get("kind") == "app" and payment.get("item_id"):
        key, _, item_id = str(payment["item_id"]).partition(":")
        try:
            pay_apps.enqueue(key, charge, "payment", payment["user_id"], item_id, payment["amount"])
        except Exception as e:
            # событие не встало в очередь — оставляем платёж в 'received', replay повторит
            paydb.set_status(charge, "received", f"enqueue: {type(e).__name__}: {e}")
            traceback.print_exc()
            return None
    paydb.set_status(charge, "fulfilled", "")
    return res


def _who(uid):
    u = get_user(uid) or {}
    name = (u.get("first_name") or "—").replace("<", "&lt;")
    nick = f" @{u['username']}" if u.get("username") else ""
    return f"<b>{name}</b>{nick} · <code>{uid}</code>"


async def notify_owners(text):
    """Сообщение о платеже владельцам (не всем админам — деньги видят только владельцы)."""
    if not int(get_setting("notify_purchases") or 0):
        return
    for owner in sorted(config.OWNER_IDS):
        await tell_user(owner, text)


def describe_item(kind, nc, days, stars, res):
    if kind in ("nc", "nc_custom", "legacy"):
        return f"🪙 Монеты: <b>{nc} NC</b>"
    if kind == "vip":
        return f"💎 VIP на <b>{days} дн.</b>"
    got = f" · бонус {res['nc']} NC" if res and res.get("nc") else ""
    return f"❤️ Донат (поддержка проекта){got}"


async def tell_user(uid, text):
    for b in (main_bot, bot):
        if b is None:
            continue
        try:
            await b.send_message(uid, text)
            return
        except Exception:
            continue


@dp.message(F.successful_payment)
async def paid(message: Message):
    sp = message.successful_payment
    uid = message.from_user.id
    ensure_user(message.from_user)
    parsed = parse_payload(sp.invoice_payload)
    if not parsed:      # неизвестный товар: фиксируем, выдачу решит админ
        paydb.record_received(uid, sp.total_amount, sp.telegram_payment_charge_id, "support")
        paydb.set_status(sp.telegram_payment_charge_id, "failed", f"payload: {sp.invoice_payload[:80]}")
        await message.answer(tx(uid, "paid_fail", id=sp.telegram_payment_charge_id))
        return
    kind, item_id, nc, days, _stars = parsed
    rec = paydb.record_received(uid, sp.total_amount, sp.telegram_payment_charge_id,
                                kind, item_id, nc, days, source_bot_id=paydb.get_source(uid))
    if rec is None:      # повторная доставка того же платежа
        return
    res = await deliver(paydb.get_payment(sp.telegram_payment_charge_id))
    if res is None:
        await message.answer(tx(uid, "paid_fail", id=sp.telegram_payment_charge_id))
        await notify_owners(f"⚠️ <b>Оплата получена, выдача не завершилась</b>\n👤 {_who(uid)}\n"
                            f"⭐ {sp.total_amount}\n🧾 <code>{sp.telegram_payment_charge_id}</code>\n"
                            "Бот повторит выдачу автоматически; если не выйдет — проверь вручную.")
        return
    if kind == "app":
        key, _, item_id = str(item_id).partition(":")
        app, item = pay_apps.get_app(key) or {}, pay_apps.get_item(key, item_id) or {}
        # событие уже поставлено в очередь внутри deliver() (идемпотентно)
        await message.answer(f"✅ <b>Оплачено</b> · {esc_(item.get('title', item_id))}\n"
                             f"Товар будет выдан в боте «{esc_(app.get('title', key))}».")
        await notify_owners(
            f"💰 <b>Оплата для приложения «{esc_(app.get('title', key))}»</b>\n\n👤 {_who(uid)}\n"
            f"🛒 {esc_(item.get('title', item_id))}\n⭐ <b>{sp.total_amount} Stars</b>\n"
            f"🧾 <code>{sp.telegram_payment_charge_id}</code>")
        return
    await message.answer(delivery_text(uid, {"kind": kind, "vip_days": days}, res))
    if main_bot is not None:
        await send_sticker(main_bot, uid, "vip" if kind == "vip" else "purchase")
    await notify_owners(
        "💰 <b>Новая оплата</b>\n\n"
        f"👤 {_who(uid)}\n"
        f"{describe_item(kind, nc, days, sp.total_amount, res)}\n"
        f"⭐ Оплачено: <b>{sp.total_amount} Stars</b>\n"
        f"🎁 Выдано: <b>{(str(res['nc']) + ' NC') if res.get('nc') else ''}"
        f"{(' · VIP до ' + res['vip_until'].strftime('%d.%m.%Y')) if res.get('vip_until') else ''}</b>\n"
        f"🧾 <code>{sp.telegram_payment_charge_id}</code>")


async def send_picker(target, uid, title, stars, stars_cb, crypto_cb, bonus_nc_line=None, usd_override=None):
    """Экран «как оплатить»: Stars или USDT. У VIP навсегда фиксированная цена 666 USDT."""
    usd = float(usd_override) if usd_override is not None else crypto_pay.usd_for_stars(stars)
    pct = crypto_pay.bonus_pct()
    bonus = tx(uid, "crypto_bonus", pct=pct) if (pct and bonus_nc_line) else ""
    text = tx(uid, "pick_method", title=title, stars=stars, usd=f"{usd:.2f}", bonus=bonus)
    rows = [[(tx(uid, "b_stars"), stars_cb)], [(tx(uid, "b_crypto"), crypto_cb)],
            [(tx(uid, "back"), "m_home")]]
    await target.answer(text, reply_markup=kbd(rows))


def delivery_text(uid, row, res):
    """Текст «что выдано» после оплаты: Stars и USDT используют один и тот же."""
    from services import plans as _plans
    kind = (row or {}).get("kind")
    nc_out = res.get("nc")
    if kind in ("nc", "nc_custom", "legacy"):
        text = tx(uid, "paid_nc", nc=nc_out)
    elif kind == "vip":
        if _plans.is_lifetime(_plans.by_days(int((row or {}).get("vip_days") or 0))):
            text = tx(uid, "paid_vip_life")
        else:
            text = tx(uid, "paid_vip", until=res["vip_until"].strftime("%d.%m.%Y %H:%M UTC")
                      if res.get("vip_until") else "—")
    else:
        text = tx(uid, "paid_don", bonus=tx(uid, "paid_bonus", nc=nc_out) if nc_out else "")
    gift = int(res.get("vip_bonus_hours") or 0)
    if gift:
        text += "\n" + tx(uid, "paid_vip_gift", hours=gift)
    return text


def _what(uid, kind, nc=0, days=0):
    if kind == "nc":
        return tx(uid, "what_nc", nc=nc)
    if kind == "vip":
        from services import plans as _plans
        if _plans.is_lifetime(_plans.by_days(int(days or 0))):
            return tx(uid, "what_vip_life")
        return tx(uid, "what_vip", days=days)
    return tx(uid, "what_don")


async def send_crypto(chat_id, uid, kind, *, pkg=None, plan=None, stars=None, usd=None):
    """Создаёт счёт в USDT и присылает кнопку «Оплатить». Деньги — владельцу (CRYPTO_PAY_TOKEN)."""
    if not crypto_pay.enabled():
        return await bot.send_message(chat_id, tx(uid, "crypto_off"))
    nc = days = 0
    item_id = None
    if kind == "nc":
        stars_eq = int(pkg["stars"])
        usd_v = crypto_pay.usd_for_stars(stars_eq)
        nc = crypto_pay.bonus_nc(pkg["nc"])
        item_id = int(pkg["id"])
        title = tx(uid, "inv_nc_t", nc=nc)
    elif kind == "vip":
        from services import plans as _plans
        stars_eq = int(plan["stars"])
        usd_v = float(plan.get("usd") or crypto_pay.usd_for_stars(stars_eq))
        days = int(plan["days"])
        title = tx(uid, "inv_vip_life_t") if _plans.is_lifetime(plan) else tx(uid, "inv_vip_t", days=days)
    else:
        if usd is not None:
            usd_v = float(usd)
            stars_eq = crypto_pay.stars_for_usd(usd_v)
        else:
            stars_eq = int(stars)
            usd_v = crypto_pay.usd_for_stars(stars_eq)
        title = tx(uid, "inv_don_t")
    try:
        inv = await crypto_pay.create_invoice(uid, kind, item_id, nc, days, stars_eq, usd_v, title)
    except Exception as e:
        traceback.print_exc()
        return await bot.send_message(chat_id, tx(uid, "crypto_err") + f"\n<i>{type(e).__name__}</i>")
    what = _what(uid, kind, nc=nc, days=days)
    await bot.send_message(
        chat_id, tx(uid, "crypto_made", usd=inv["usd"], asset=inv["asset"], what=what),
        reply_markup=kbd([[(tx(uid, "crypto_pay_btn"), inv["url"])],
                          [(tx(uid, "crypto_check_btn"), f"cbchk_{inv['invoice_id']}")]]))


async def crypto_paid(row):
    """Вызывается при оплате счёта в USDT: тот же путь выдачи, что и у Stars.
    Бросает исключение при сбое выдачи — счёт останется активным и будет проверен снова."""
    uid = int(row["user_id"])
    charge = f"cb:{row['invoice_id']}"
    paydb.record_received(uid, int(row["stars_eq"]), charge, row["kind"], row["item_id"],
                          int(row["nc"]), int(row["vip_days"]), source_bot_id=None)   # без доли зеркал
    payment = paydb.get_payment(charge)
    if payment and payment.get("status") == "fulfilled":
        return
    res = await deliver(payment)
    if res is None:
        raise RuntimeError(f"выдача {charge} не завершилась")
    text = delivery_text(uid, row, res)
    await tell_user(uid, tx(uid, "crypto_paid_ok", usd=row["usd"], asset=crypto_pay.asset()) + "\n" + text)
    await notify_owners(
        "💎 <b>Оплата криптой</b>\n\n"
        f"👤 {_who(uid)}\n"
        f"{describe_item(row['kind'], int(res['nc'] or 0), int(row['vip_days'] or 0), int(row['stars_eq']), res)}\n"
        f"💵 <b>{row['usd']} {crypto_pay.asset()}</b>\n"
        f"🧾 <code>{row['invoice_id']}</code>")


async def crypto_loop():
    """Опрашивает счета в USDT каждые 20 секунд (для polling-режима)."""
    while True:
        try:
            await crypto_pay.poll_once(crypto_paid)
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(20)


async def vip_expiry_once():
    """Пишет «У вас закончился VIP» один раз на каждое окончание. При первом запуске
    уже истёкшие VIP помечаются молча, чтобы не разослать старые уведомления."""
    from database.db import conn_ctx, DT_FMT, utcnow, vip_info
    now = utcnow().strftime(DT_FMT)
    with conn_ctx() as c:
        rows = [(r[0], r[1]) for r in c.execute(
            "SELECT user_id, vip_until FROM users WHERE vip_until IS NOT NULL AND vip_until <= ?",
            (now,)).fetchall()]
    with paydb.pay_conn() as p:
        seeded = p.execute("SELECT 1 FROM pay_meta WHERE k = 'vip_seeded'").fetchone()
        if not seeded:
            for uid, until in rows:
                p.execute("INSERT OR IGNORE INTO vip_notified (user_id, until) VALUES (?, ?)", (uid, until))
            p.execute("INSERT INTO pay_meta (k, v) VALUES ('vip_seeded', '1') ON CONFLICT(k) DO UPDATE SET v = excluded.v")
            return
    for uid, until in rows:
        with paydb.pay_conn() as p:
            done = p.execute("SELECT until FROM vip_notified WHERE user_id = ?", (uid,)).fetchone()
            if done and done[0] == until:
                continue
            p.execute("INSERT INTO vip_notified (user_id, until) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET until = excluded.until, at = CURRENT_TIMESTAMP", (uid, until))
        if not vip_info(uid)["active"]:          # VIP активен по другой причине — не пишем
            await tell_user(uid, tx(uid, "vip_expired"))


async def vip_expiry_loop():
    while True:
        try:
            await vip_expiry_once()
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(600)


def esc_(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def app_delivery_once(limit=5):
    """Доставляет ограниченную пачку событий приложений (без фонового цикла)."""
    import aiohttp
    delivered = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as ses:
        for ev in pay_apps.pending_events(limit=limit):
            app = pay_apps.get_app(ev["app_key"])
            if not app or not app["webhook_url"]:
                continue
            body = ev["body"].encode()
            try:
                async with ses.post(app["webhook_url"], data=body, headers={
                        "Content-Type": "application/json",
                        "X-Nexora-Signature": pay_apps.sign(app["secret"], body)}) as response:
                    ok = 200 <= response.status < 300
                    pay_apps.mark_event(ev["id"], ok, "" if ok else f"HTTP {response.status}")
                    delivered += int(ok)
            except Exception as error:
                pay_apps.mark_event(ev["id"], False, f"{type(error).__name__}")
    return delivered


async def app_delivery_loop():
    """Polling-режим: регулярно доставляет ожидающие webhook-события приложений."""
    while True:
        try:
            await app_delivery_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(20)


async def maintenance_once():
    """Один проход служебных задач Pay для cron/serverless окружения."""
    results = {}
    jobs = (
        ("crypto_paid", lambda: crypto_pay.poll_once(crypto_paid)),
        ("vip_expiry", vip_expiry_once),
        ("payment_replay", lambda: replay_once(limit=5)),
        ("app_delivery", lambda: app_delivery_once(limit=2)),
    )
    for name, operation in jobs:
        try:
            results[name] = await operation()
        except Exception as error:
            results[name] = f"error:{type(error).__name__}"
            print(f"[NEXORA Pay] maintenance {name} failed: {type(error).__name__}")
    return results


@dp.message(Command("apps"), F.from_user.id.in_(config.OWNER_IDS))
async def apps_cmd(message: Message):
    apps = pay_apps.list_apps()
    if not apps:
        await message.answer(
            "📦 <b>Приложения Nexora Pay</b>\n\nПока пусто. Создать:\n"
            "<code>/newapp ключ Название https://webhook.url</code>\n"
            "Товар: <code>/additem ключ товар цена Название</code>")
        return
    lines = []
    for a in apps:
        st = pay_apps.app_stats(a["app_key"])
        lines.append(f"{'🟢' if a['active'] else '⚫'} <b>{esc_(a['title'])}</b> · <code>{a['app_key']}</code>\n"
                     f"   webhook: {esc_(a['webhook_url'] or 'не задан')}\n"
                     f"   платежей {st['payments']} · {st['stars']}⭐ · в очереди {st['pending_events']}")
        for i in pay_apps.list_items(a["app_key"]):
            lines.append(f"   • <code>{i['item_id']}</code> {esc_(i['title'])} — {i['stars']}⭐"
                         f"{'' if i['active'] else ' (выкл)'}")
    await message.answer("📦 <b>Приложения Nexora Pay</b>\n\n" + "\n".join(lines) +
                         "\n\n/newapp · /additem · /delitem · /setwebhook · /appsecret · /appoff · /appon · /delapp")


@dp.message(Command("newapp"), F.from_user.id.in_(config.OWNER_IDS))
async def newapp_cmd(message: Message):
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 3:
        await message.answer("Использование: <code>/newapp ключ Название [webhook_url]</code>")
        return
    title, hook = parts[2], ""
    if len(parts) == 4:
        hook = parts[3].strip()
    elif title.startswith("http"):
        title, hook = parts[1], title
    if hook and not hook.startswith(("http://", "https://")):
        await message.answer("⚠️ webhook должен начинаться с https://")
        return
    try:
        secret = pay_apps.create_app(parts[1], title, message.from_user.id, hook)
    except ValueError as e:
        await message.answer(f"⚠️ {esc_(e)}")
        return
    await message.answer(
        f"✅ Приложение <b>{esc_(title)}</b> создано.\n\n🔑 Секрет (покажу один раз, храни в .env):\n"
        f"<code>{secret}</code>\n\nДобавь товар: <code>/additem {parts[1].lower()} vip30 150 VIP 30 дней</code>\n"
        f"Ссылка: <code>https://t.me/{(await bot.me()).username}?start=app_{parts[1].lower()}_vip30</code>")


@dp.message(Command("additem"), F.from_user.id.in_(config.OWNER_IDS))
async def additem_cmd(message: Message):
    parts = (message.text or "").split(maxsplit=4)
    if len(parts) < 5 or not parts[3].isdigit() or not pay_apps.get_app(parts[1]):
        await message.answer("Использование: <code>/additem ключ товар цена_в_Stars Название</code>")
        return
    try:
        pay_apps.set_item(parts[1], parts[2], parts[4], int(parts[3]))
    except ValueError as e:
        await message.answer(f"⚠️ {esc_(e)}")
        return
    await message.answer(f"✅ Товар <code>{parts[2].lower()}</code> — {parts[3]}⭐ сохранён.\n"
                         f"Ссылка: <code>https://t.me/{(await bot.me()).username}?start=app_{parts[1].lower()}_{parts[2].lower()}</code>")


@dp.message(Command("delitem"), F.from_user.id.in_(config.OWNER_IDS))
async def delitem_cmd(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Использование: <code>/delitem ключ товар</code>")
        return
    pay_apps.delete_item(parts[1], parts[2])
    await message.answer("🗑 Товар удалён.")


@dp.message(Command("setwebhook"), F.from_user.id.in_(config.OWNER_IDS))
async def setwebhook_cmd(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 3 or not pay_apps.get_app(parts[1]) or not parts[2].startswith(("http://", "https://")):
        await message.answer("Использование: <code>/setwebhook ключ https://url</code>")
        return
    pay_apps.update_app(parts[1], webhook_url=parts[2])
    await message.answer("✅ Webhook сохранён. Накопившиеся события будут отправлены.")


@dp.message(Command("appsecret"), F.from_user.id.in_(config.OWNER_IDS))
async def appsecret_cmd(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 2 or not pay_apps.get_app(parts[1]):
        await message.answer("Использование: <code>/appsecret ключ</code> — выпускает НОВЫЙ секрет (старый перестанет работать).")
        return
    await message.answer(f"🔑 Новый секрет:\n<code>{pay_apps.rotate_secret(parts[1])}</code>")


@dp.message(Command("appoff", "appon", "delapp"), F.from_user.id.in_(config.OWNER_IDS))
async def appswitch_cmd(message: Message):
    parts = (message.text or "").split()
    cmd = parts[0].lstrip("/").split("@")[0]
    if len(parts) != 2 or not pay_apps.get_app(parts[1]):
        await message.answer(f"Использование: <code>/{cmd} ключ</code>")
        return
    if cmd == "delapp":
        pay_apps.delete_app(parts[1])
    else:
        pay_apps.update_app(parts[1], active=1 if cmd == "appon" else 0)
    await message.answer("✅ Готово.")


async def replay_once(limit=20):
    """Повторяет ограниченное число платежей, полученных, но не выданных."""
    recovered = 0
    for payment in paydb.unfulfilled()[:max(1, int(limit))]:
        if await deliver(payment) is not None:
            await tell_user(payment["user_id"], "✅ NEXORA Pay: покупка выдана / purchase delivered.")
            recovered += 1
    return recovered


async def replay_loop():
    """Polling-режим: докручивает платежи после сбоев каждые пять минут."""
    while True:
        try:
            await replay_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(300)


# ---------- возврат (только админ) ----------

@dp.message(Command("refund"), F.from_user.id.in_(config.ADMIN_IDS))
async def refund(message: Message):
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Использование: <code>/refund ID_платежа</code> (charge_id из раздела «Платежи» или истории).")
        return
    p = paydb.get_payment(parts[1])
    if not p:
        await message.answer("Платёж не найден.")
        return
    if p["status"] == "refunded":
        await message.answer("Этот платёж уже возвращён.")
        return
    if p["status"] not in ("fulfilled", "received", "refund_pending", "failed"):
        await message.answer(f"Статус платежа «{p['status']}» — возврат невозможен.")
        return
    if p["status"] != "refund_pending":
        if p["status"] == "failed":
            # товар по такому платежу не выдавался (например, неизвестный payload) —
            # откатывать нечего, просто возвращаем Stars
            paydb.set_status(p["charge_id"], "refund_pending", "возврат без отката (товар не выдан)")
        else:
            ok, info = shop.reverse(p)
            if not ok:
                await message.answer(f"❌ Откат не выполнен: {info}. Возврат Stars не сделан.")
                return
            paydb.set_status(p["charge_id"], "refund_pending", "товар откатан, ждём возврат Stars")
    try:
        await bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=p["charge_id"])
    except Exception as e:
        await message.answer(f"⚠️ Товар откатан, но Telegram отклонил возврат: {e}\n"
                             "Повтори <code>/refund</code> с тем же ID — откат повторно не выполнится.")
        return
    paydb.set_status(p["charge_id"], "refunded", f"by {message.from_user.id}")
    if p["kind"] == "app" and p.get("item_id"):
        k, _, it = str(p["item_id"]).partition(":")
        pay_apps.enqueue(k, p["charge_id"], "refund", p["user_id"], it, p["amount"])
    from database.db import add_admin_log
    add_admin_log(message.from_user.id, "payment_refund", details=f"{p['amount']}⭐", target=p["charge_id"])
    await message.answer("✅ Возврат выполнен.")
    await notify_owners(f"↩️ <b>Возврат</b> {p['amount']}⭐ · {_who(p['user_id'])}\n"
                        f"🧾 <code>{p['charge_id']}</code> · выполнил <code>{message.from_user.id}</code>")
    await tell_user(p["user_id"], tx(p["user_id"], "refunded", id=p["charge_id"][:16]))


async def main():
    init_db()
    paydb.init_pay_db()
    pay_apps.ensure_schema()
    try:
        from services import emoji
        emoji.load_from_db()
    except Exception:
        pass
    for attempt in range(1, 11):      # сеть/VPN могут моргнуть при старте
        try:
            await bot.delete_webhook(drop_pending_updates=False)
            break
        except Exception as e:
            print(f"Нет связи с Telegram (попытка {attempt}/10): {type(e).__name__}. Повтор через 5 с…")
            if attempt == 10:
                raise
            await asyncio.sleep(5)
    crypto_pay.ensure_schema()
    crypto_pay.autoconfigure()
    task = asyncio.create_task(replay_loop())
    task2 = asyncio.create_task(app_delivery_loop())
    task3 = asyncio.create_task(crypto_loop())
    task4 = asyncio.create_task(vip_expiry_loop())
    print("Nexora Pay запущен!")
    try:
        await dp.start_polling(bot)
    finally:
        for t_ in (task, task2, task3, task4):
            t_.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Nexora Pay остановлен.")
