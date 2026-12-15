from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS
from database.content import free_views_status, get_user_content_stats
from database.db import get_economy_history, get_setting, get_user, utcnow, parse_dt, vip_info
from database.referrals import get_referral_stats, referral_overview
from database.social import (
    approved_mirrors,
    list_instances,
    redeem_promo,
    submit_mirror,
)
from handlers.common import esc, fmt_date, fmt_dt, kb, menu_btn, ref_link, safe_edit
from keyboards.user import main_keyboard
from services import botpool
from services.i18n import t
from handlers.start import lang_keyboard

router = Router()


class PromoState(StatesGroup):
    code = State()


class MirrorState(StatesGroup):
    username = State()


def profile_markup(lang, uid=None):
    from database import favs
    from database.db import get_setting as _g
    fav_row = []
    if uid and int(_g("feat_favs") or 0):
        fav_row = [[(("⭐ Favorites" if lang == "en" else "⭐ Избранное") + f" ({favs.count(uid)})", "favs_0")]]
    from database import gifts as _gf
    from services.features import is_on
    extra = []
    if uid and is_on("transfer"):
        extra.append(("🎁 Gift NC" if lang == "en" else "🎁 Подарить NC", "p_gift"))
    if uid and is_on("notify"):
        on = _gf.notify_on(uid)
        extra.append((("🔔 Broadcasts: on" if on else "🔕 Broadcasts: off") if lang == "en"
                      else ("🔔 Рассылки: вкл" if on else "🔕 Рассылки: выкл"), "p_notify"))
    return kb([
        [(t(lang, "btn_profile_refs"), "ref_list")],
        *fav_row,
        *([extra] if extra else []),
        [(t(lang, "btn_history"), "p_history"), (t(lang, "btn_promo"), "p_promo")],
        [(t(lang, "btn_lang"), "p_lang"), (t(lang, "btn_mirrors"), "p_mirrors")],
    ])


def _bar(done, total, width=10):
    fill = 0 if total <= 0 else max(0, min(width, int(width * done / total)))
    return "▰" * fill + "▱" * (width - fill)


async def render_profile(bot, lang, user):
    """Экран профиля. Имя берётся из Telegram в момент показа; XP в числах не показывается."""
    from database.economy_ext import level_info
    from database.social import get_user_rank
    uid = user.id
    u = get_user(uid) or {}
    cs = get_user_content_stats(uid)
    vip = vip_info(uid)
    if vip["active"]:
        from services import plans as _plans
        fv = free_views_status(uid)
        vip_line = t(lang, "vip_line_life", free=fv["photos_left"]) \
            if _plans.is_lifetime_dt(vip["until"]) \
            else t(lang, "vip_line_on", until=fmt_dt(vip["until"]), free=fv["photos_left"])
    else:
        vip_line = t(lang, "vip_line_off")
    level, cur, need = level_info(u.get("xp", 0))
    titles = t(lang, "lvl_titles").split("|")
    title = titles[min(len(titles) - 1, [1, 3, 6, 10, 15, 25, 40].index(
        max(x for x in [1, 3, 6, 10, 15, 25, 40] if x <= level)))]
    from database.db import get_user_title
    from handlers.common import is_admin
    custom = get_user_title(uid)          # звание, которое выдал владелец
    if custom:
        title = custom
    role = "👑 владелец" if uid in ADMIN_IDS else ("🛡 админ" if is_admin(uid) else "")
    rank, _ = get_user_rank(uid, "xp", "all")
    since = parse_dt(u.get("registered_at")) if u.get("registered_at") else None
    days = max(1, (utcnow() - since).days + 1) if since else 1
    ov = referral_overview(uid)
    badge = (t(lang, "vip_badge") if vip["active"] else "")
    if role:
        badge = (badge + " · " if badge else "") + role
    text = t(lang, "profile2", name=esc(user.full_name), badge=badge,
             uid=uid, level=level, title=title,
             bar=f"{_bar(cur, need)} <code>{cur}/{need}</code> XP",
             rank=f"#{rank}" if rank else "—",
             balance="∞" if role else u.get("coins", 0),
             views=u.get("photos_viewed", 0) + u.get("videos_viewed", 0),
             pv=u.get("photos_viewed", 0), vv=u.get("videos_viewed", 0),
             up=cs["total"], ap=cs["approved"], friends=ov["total"],
             refnc=ov["reg_nc"] + ov["act_nc"], vip=vip_line, days=days,
             link=await ref_link(bot, uid))
    from database import streaks
    from database.db import get_setting as _gs
    extra = ""
    si = streaks.info(uid)
    if int(_gs("streak_enabled") or 0):
        start = int(_gs("streak_start_days") or 3)
        if si["streak"]:
            extra += (f"🔥 Series: <b>{si['streak']}</b> d. · best {si['best']}" if lang == "en"
                      else f"🔥 Серия: <b>{si['streak']}</b> дн. · рекорд {si['best']}")
            if si["streak"] < start:
                extra += (f" · coins from day {start}" if lang == "en" else f" · монеты с {start}-го дня")
            extra += "\n"
    if int(_gs("feat_badges") or 0):
        b = streaks.badges(uid, lang)
        if b:
            extra += "🏅 " + " · ".join(b) + "\n"
    if extra:
        head, sep, tail = text.rpartition("\n\n🔗")
        text = head + "\n" + extra.rstrip("\n") + "\n\n🔗" + tail if sep else text + "\n" + extra
    return text


@router.message(menu_btn("btn_profile"))
@router.message(Command("profile"))
async def profile(message: Message, bot, lang: str, state: FSMContext):
    await state.clear()
    await message.answer(await render_profile(bot, lang, message.from_user),
                         reply_markup=profile_markup(lang, message.from_user.id), disable_web_page_preview=True)


@router.callback_query(F.data == "p_history")
async def history(callback: CallbackQuery, lang: str):
    rows = get_economy_history(callback.from_user.id, 15)
    if not rows:
        text = t(lang, "history_empty")
    else:
        text = t(lang, "history_title", rows="\n".join(
            f"{'➕' if r['amount'] > 0 else '➖'} <b>{abs(r['amount'])}</b> NC — "
            f"{esc((r['reason'] or '')[:50])} <i>({(r['created_at'] or '')[:10]})</i>"
            for r in rows))
    await callback.answer()
    await callback.message.answer(text)


# ---------- промокоды ----------

@router.callback_query(F.data == "p_promo")
async def promo_start(callback: CallbackQuery, lang: str, state: FSMContext):
    await state.set_state(PromoState.code)
    await callback.answer()
    await callback.message.answer(t(lang, "promo_ask"))


async def _redeem(message: Message, lang: str, code: str):
    res = redeem_promo(message.from_user.id, code)
    if res["ok"]:
        await message.answer(t(
            lang, "promo_ok",
            nc=t(lang, "promo_nc", n=res["nc"]) if res["nc"] else "",
            vip=t(lang, "promo_vip", d=res["vip_days"]) if res["vip_days"] else ""))
    else:
        key = {"expired": "promo_expired", "exhausted": "promo_exhausted",
               "used": "promo_used"}.get(res["error"], "promo_invalid")
        await message.answer(t(lang, key))


@router.message(PromoState.code, F.text)
async def promo_code(message: Message, lang: str, state: FSMContext):
    await state.clear()
    await _redeem(message, lang, message.text)


@router.message(Command("promo"))
async def promo_cmd(message: Message, lang: str, state: FSMContext):
    await state.clear()
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await state.set_state(PromoState.code)
        await message.answer(t(lang, "promo_ask"))
        return
    await _redeem(message, lang, parts[1])


# ---------- язык ----------

@router.callback_query(F.data == "p_lang")
async def lang_menu(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("🌐", reply_markup=lang_keyboard("lang_"))


@router.message(Command("lang"))
async def lang_cmd(message: Message):
    await message.answer("🌐", reply_markup=lang_keyboard("lang_"))


# ---------- зеркала ----------

@router.callback_query(F.data == "p_mirrors")
async def mirrors(callback: CallbackQuery, lang: str, state: FSMContext):
    """«Зеркала» в профиле = экран создания своего зеркала (одно сообщение, правится на месте)."""
    await state.clear()
    await callback.answer()
    from handlers.partners import _home
    await _home(callback.message, callback.from_user.id, callback.bot)


@router.callback_query(F.data == "mirror_submit")
async def mirror_submit_start(callback: CallbackQuery, lang: str, state: FSMContext):
    """Раньше здесь была заявка по @username; теперь — сразу создание зеркала (токен или кнопка)."""
    await state.clear()
    await callback.answer()
    from handlers.partners import _home
    await _home(callback.message, callback.from_user.id, callback.bot)


@router.message(MirrorState.username, F.text)
async def mirror_submit_finish(message: Message, lang: str, state: FSMContext):
    text = message.text.strip()
    if ":" in text and len(text) > 30:      # похоже на токен — не храним и не обсуждаем
        await message.answer("⚠️ Это похоже на токен бота. Никогда не присылай токены!")
        return
    try:
        sid = submit_mirror(message.from_user.id, text, "")
    except ValueError as e:
        await message.answer(f"⚠️ {esc(e)}")
        return
    await state.clear()
    await message.answer(t(lang, "mirror_sent"))
    await botpool.notify_admins(
        f"🪞 Новая заявка на зеркало #{sid}: @{esc(text.lstrip('@'))} "
        f"от ID {message.from_user.id}. Рассмотреть: /admin → Зеркала")
