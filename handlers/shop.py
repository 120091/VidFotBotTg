"""VIP, покупка NC и поддержка проекта. Оплата — в боте Nexora Pay."""
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from config import PAY_BOT_USERNAME
from database.content import free_views_status
from database.db import conn_ctx, get_setting, vip_info
from database.shop import list_packages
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


async def send_buy_page(message, uid, lang):
    from database.db import get_balance
    if not get_setting("purchases_enabled"):
        await message.answer(t(lang, "buy_off"))
        return
    rows = [[(t(lang, "btn_pkg", nc=p["nc"], stars=p["stars"]), pay_link(f"pkg_{p['id']}"))]
            for p in list_packages(True)]
    await message.answer(t(lang, "buy_page", balance=get_balance(uid)),
                         reply_markup=kb(rows) if rows else None)


def shop_view(uid, lang):
    from database.db import get_balance
    info = vip_info(uid)
    vip = t(lang, "shop_vip_on", until=fmt_dt(info["until"])) if info["active"] else t(lang, "shop_vip_off")
    rows = []
    if get_setting("purchases_enabled"):
        rows.append([(t(lang, "btn_shop_nc"), "shop_nc")])
        rows.append([(t(lang, "btn_shop_vip", days=get_setting("vip_days"),
                        stars=get_setting("vip_price_stars")), pay_link("vip"))])
    from services.features import is_on
    if is_on("donate"):      # «Поддержать проект» теперь живёт в магазине, а не на нижней панели
        rows.append([(t(lang, "btn_shop_donate"), pay_link("donate"))])
    return t(lang, "shop_page", balance=get_balance(uid), vip=vip), kb(rows)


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
    rows = [[(t(lang, "btn_pkg", nc=p["nc"], stars=p["stars"]), pay_link(f"pkg_{p['id']}"))] for p in pk]
    rows.append([(t(lang, "btn_back"), "shop_home")])
    await safe_edit(callback.message, t(lang, "shop_nc_page", balance=get_balance(callback.from_user.id))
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
    uid = message.from_user.id
    info = vip_info(uid)
    status = t(lang, "vip_status_on", until=fmt_dt(info["until"])) if info["active"] \
        else t(lang, "vip_status_off")
    top = ""
    if get_setting("top_vip_enabled"):
        top = t(lang, "vip_top_note", n=get_setting("top_vip_count"),
                period=t(lang, "period_month" if get_setting("top_vip_period") == "month"
                         else "period_week").lower(), days=get_setting("top_vip_days"))
    from services import plans
    stars = int(get_setting("vip_price_stars"))
    price_list = "\n".join(
        f"• {plans.NAMES.get(lang, plans.NAMES['ru'])[p['key']]} — {plans.price_line(p)}"
        + (f" <i>-{p['off']}%</i>" if p["off"] else "") for p in plans.plans())
    rows = []
    if get_setting("purchases_enabled"):
        rows.append([(t(lang, "btn_vip_buy", stars=stars), pay_link("vip"))])
    if info["active"]:
        rows.append([(t(lang, "btn_vip_stats"), "vip_stats")])
    await message.answer(
        t(lang, "vip_page", status=status, free=get_setting("vip_free_photos_day"),
          mc=f"{float(get_setting('vip_mult_content')):g}",
          mr=f"{float(get_setting('vip_mult_referral')):g}",
          ma=f"{float(get_setting('vip_mult_activity')):g}",
          stars=stars, days=get_setting("vip_days"), top=top) + "\n\n" + price_list,
        reply_markup=kb(rows) if rows else None)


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
    rank, total = get_user_rank(uid, "authors", "all")
    await callback.answer()
    await callback.message.answer(t(
        lang, "vip_stats", earned=r["earned"], spent=r["spent"], refs=r["refs"],
        fp=fv["photos_left"], fv=fv["videos_left"], rank=f"{rank} ({total})" if rank else "—"))
