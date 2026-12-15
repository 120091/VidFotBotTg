from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from database.db import get_setting
from config import OWNER_IDS
from database.social import ALL_TIME_ONLY, TOP_CATEGORIES, TOP_PERIODS, get_top, get_user_rank
from handlers.common import esc, kb, menu_btn, safe_edit
from services.i18n import t

router = Router()
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def top_markup(lang, cat, period):
    cats = [(("• " if c == cat else "") + ("📦 Контент" if c == "content" else t(lang, f"top_{c}")),
             f"top:{c}:{period}") for c in TOP_CATEGORIES]
    pers = [(("• " if p == period else "") + t(lang, f"period_{p}"), f"top:{cat}:{p}")
            for p in TOP_PERIODS]
    return kb([cats[0:2], cats[2:4], cats[4:6], cats[6:]] + ([] if cat in ALL_TIME_ONLY else [pers]))


def render(lang, uid, cat, period):
    from database.economy_ext import level_info
    shown = (lambda v: f"lvl {level_info(v)[0]}") if cat == "xp" else (lambda v: v)
    rows = get_top(cat, period, 10)
    if rows:
        owner_view = uid in OWNER_IDS
        lines = []
        for r in rows:
            name = esc(r["name"])
            if owner_view:
                name = f'<a href="tg://user?id={int(r["uid"])}">{name}</a> <code>{int(r["uid"])}</code>'
            amount = (f"<b>{r['videos']}в. / {r['photos']}ф.</b>" if cat == "content"
                      else f"<b>{shown(r['total'])}</b>")
            lines.append(f"{MEDALS.get(r['rank'], str(r['rank']) + '.')} {name}"
                         f"{' 💎' if r['vip'] else ''} — {amount}")
        body = "\n".join(lines)
        rank, total = get_user_rank(uid, cat, period)
        body += t(lang, "top_you", rank=rank, total=shown(total)) if rank else t(lang, "top_you_none")
    else:
        body = t(lang, "top_empty")
    text = t(lang, "top_header", cat=("Контент" if cat == "content" else t(lang, f"top_{cat}")),
             period=t(lang, "period_all") if cat in ALL_TIME_ONLY else t(lang, f"period_{period}"), rows=body)
    if cat == "activity" and get_setting("top_vip_viewers"):
        text += t(lang, "top_vip_viewers_note", n=get_setting("top_vip_viewers_count"),
                  days=get_setting("top_vip_viewers_days"))
    if cat == "content" and get_setting("top_vip_enabled"):
        text += t(lang, "top_vip_note", n=get_setting("top_vip_count"),
                  days=get_setting("top_vip_days"))
    return text


@router.message(menu_btn("btn_tops"))
async def tops(message: Message, lang: str, state):
    await state.clear()
    await message.answer(render(lang, message.from_user.id, "content", "week"),
                         reply_markup=top_markup(lang, "content", "week"))


@router.callback_query(F.data.regexp(r"^top:\w+:\w+$"))
async def tops_cb(callback: CallbackQuery, lang: str):
    _, cat, period = callback.data.split(":")
    if cat not in TOP_CATEGORIES or period not in TOP_PERIODS:
        await callback.answer()
        return
    await callback.answer()
    await safe_edit(callback.message, render(lang, callback.from_user.id, cat, period),
                    top_markup(lang, cat, period))
