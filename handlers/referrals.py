from urllib.parse import quote

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from database.db import get_setting
from database.referrals import (
    current_event,
    get_current_referral_reward,
    get_event,
    get_milestones,
    list_referred,
    referral_overview,
)
from handlers.common import esc, kb, menu_btn, ref_link
from services.i18n import t

router = Router()


@router.message(menu_btn("btn_refs"))
async def refs_page(message: Message, bot, lang: str, state):
    await state.clear()
    uid = message.from_user.id
    link = await ref_link(bot, uid)
    o = referral_overview(uid)
    mult, event_id = current_event()
    event = ""
    if event_id:
        ev = get_event(event_id)
        event = t(lang, "refs_event", title=esc(ev["title"]), mult=f"{mult:g}")

    lines = []
    for m in o["milestones"]:
        lines.append(t(lang, "refs_milestone", photos=m["photos"], videos=m["videos"],
                       reward=m["reward"], got=m["reached"]))
    for key_n, key_r, what in (("ref_per_photos_n", "ref_per_photos_reward", "what_photos"),
                               ("ref_per_videos_n", "ref_per_videos_reward", "what_videos")):
        n, r = int(get_setting(key_n)), int(get_setting(key_r))
        if n > 0 and r > 0:
            lines.append(t(lang, "refs_per", n=n, what=t(lang, what), reward=r))

    from database.economy_ext import goals_progress
    n_active, goals, nxt = goals_progress(uid)
    glines = [t(lang, "refs_goal_done" if done else "refs_goal_todo", n=g["friends"], reward=g["reward"])
              for g, done in goals]
    if glines:
        gtxt = t(lang, "refs_goals_title") + "\n" + "\n".join(glines)
        gtxt += (t(lang, "refs_goal_next", left=max(0, nxt["friends"] - n_active), reward=nxt["reward"])
                 if nxt else t(lang, "refs_goal_all"))
        gtxt += "\n" + t(lang, "refs_goal_note", n=int(get_setting("friend_active_views")))
    else:
        gtxt = ""
    if lines:
        gtxt += "\n\n" + "\n".join(lines)
    text = t(lang, "refs_page2", link=link, total=o["total"], active=n_active,
             earned=o["reg_nc"] + o["act_nc"], reward=get_current_referral_reward(),
             event=event, goals=gtxt)
    share = f"https://t.me/share/url?url={quote(link)}&text={quote(t(lang, 'share_text'))}"
    await message.answer(text, reply_markup=kb([
        [(t(lang, "btn_ref_share"), share)],
        [(t(lang, "btn_ref_list"), "ref_list")]]), disable_web_page_preview=True)


@router.callback_query(F.data == "ref_list")
async def ref_list(callback: CallbackQuery, lang: str):
    rows = list_referred(callback.from_user.id, 20)
    await callback.answer()
    if not rows:
        await callback.message.answer(t(lang, "refs_list_empty"))
        return
    lines = []
    for r in rows:
        name = esc(r["first_name"] or (("@" + r["username"]) if r["username"] else "—"))
        st = "✅ активен" if r["activity_reward"] else "👀 зарегистрирован"
        lines.append(f"• {name} — {st}: 📸 {r['photos_viewed']} · 🎬 {r['videos_viewed']} · "
                     f"+{r['reg_reward'] + r['activity_reward']} NC")
    await callback.message.answer(t(lang, "refs_list_title", rows="\n".join(lines)))
