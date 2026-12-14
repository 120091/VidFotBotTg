"""GOD PANEL: поля событий, переключатели функций, эмодзи, цели друзей, XP/топы."""
import html

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import conn_ctx, get_setting, set_setting
from database.economy_ext import add_goal, delete_goal, list_goals, update_goal
from database.referrals import get_event
from handlers.admin.base import S, audit, back_row, new_router
from handlers.common import esc, kb, safe_edit
from services import emoji, features

router = new_router()


# ---------- поля события ----------
EV_FIELDS = {
    "mult_photo": ("📸 множитель награды за фото", "float", 1, 100),
    "mult_video": ("🎬 множитель награды за видео", "float", 1, 100),
    "mult_task": ("📋 множитель наград за задания", "float", 1, 100),
    "mult_xp": ("⭐ множитель опыта", "float", 1, 100),
    "referral_multiplier": ("👥 множитель реферальных наград", "float", 1, 100),
    "view_discount": ("🏷 скидка на просмотр, %", "int", 0, 90),
    "bonus_nc": ("🎁 бонус NC при первой активности в событии", "int", 0, 100000),
}


@router.callback_query(F.data.regexp(r"^god_evf_\d+_\w+$"))
async def evf_start(callback: CallbackQuery, state: FSMContext):
    _, _, eid, field = callback.data.split("_", 3)
    if field not in EV_FIELDS:
        await callback.answer()
        return
    await state.set_state(S.ext_edit)
    await state.update_data(kind="event", eid=int(eid), field=field)
    await callback.answer()
    label, typ, lo, hi = EV_FIELDS[field]
    await callback.message.answer(f"✏️ {label}\nДопустимо: {lo}…{hi}. Отправь число. /cancel — отмена")


async def _evf_save(message, d):
    label, typ, lo, hi = EV_FIELDS[d["field"]]
    try:
        v = float(message.text.replace(",", "."))
        if not lo <= v <= hi:
            raise ValueError
        v = int(v) if typ == "int" else v
    except ValueError:
        await message.answer(f"⚠️ Число от {lo} до {hi}.")
        return False
    with conn_ctx() as c:
        c.execute(f"UPDATE nexora_events SET {d['field']} = ? WHERE id = ?", (v, d["eid"]))
    audit(message, "event_edit", f"event:{d['eid']}", f"{d['field']}={v}")
    from handlers.admin.events_admin import ev_kb, ev_text
    e = get_event(d["eid"])
    await message.answer("✅ Сохранено.\n\n" + ev_text(e), reply_markup=ev_kb(e))
    return True


# ---------- переключатели функций ----------
@router.callback_query(F.data == "god_feat")
async def feat_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit(callback.message, *_feat_view())


def _feat_view():
    rows, lines = [], []
    for name, title in features.TITLES.items():
        on = features.is_on(name)
        lines.append(f"{'✅' if on else '⛔'} {title}")
        rows.append([(("🔴 Выключить " if on else "🟢 Включить ") + title[:24], f"god_ft_{name}")])
    mode = "показать сообщение" if int(get_setting("feat_off_silent") or 0) == 0 else "молчать"
    rows.append([(f"🔕 Если выключено: {mode}", "god_ft__silent")])
    rows.append(back_row())
    return ("🧩 <b>Функции бота</b>\n\nВыключенная функция при нажатии отвечает: "
            "«Извините, данная функция сейчас недоступна» (или молчит).\n\n" + "\n".join(lines),
            kb(rows))


@router.callback_query(F.data.regexp(r"^god_ft_\w*$"))
async def feat_toggle(callback: CallbackQuery):
    name = callback.data[len("god_ft_"):]
    if name == "_silent":
        set_setting("feat_off_silent", 0 if int(get_setting("feat_off_silent") or 0) else 1)
    elif name in features.TITLES:
        set_setting(features.key_of(name), 0 if features.is_on(name) else 1)
        audit(callback, "feature", name, "on" if features.is_on(name) else "off")
    await callback.answer("Готово")
    await safe_edit(callback.message, *_feat_view())


# ---------- анимированные эмодзи ----------
def _emoji_text():
    sets = emoji.LOADED.get("sets") or {}
    return ("✨ <b>Анимированные эмодзи</b>\n\n"
            f"Статус: {'✅ включены' if emoji.enabled() else '⛔ выключены'}\n"
            f"Подставляется эмодзи: <b>{len(emoji.MAP)}</b>\n"
            f"Наборы: {', '.join(f'{k} ({v})' for k, v in sets.items()) or '—'}\n"
            + (f"⚠️ {html.escape(str(emoji.LOADED['error']))}\n" if emoji.LOADED.get("error") else "")
            + f"\nНаборы (через запятую): <code>{esc(get_setting('emoji_sets'))}</code>\n\n"
            "Нужен Telegram Premium у владельца бота. Если эмодзи недоступны, бот показывает обычные.")


def _emoji_kb():
    return kb([[("🔁 " + ("Выключить" if emoji.enabled() else "Включить"), "god_em_tog"),
                ("🔄 Перезагрузить", "god_em_reload")],
               [("✏️ Изменить наборы", "god_em_sets")], back_row()])


@router.callback_query(F.data == "god_emoji")
@router.message(Command("emoji"))
async def emoji_home(event, bot=None, state: FSMContext = None):
    if state:
        await state.clear()
    if isinstance(event, CallbackQuery):
        await event.answer()
        await safe_edit(event.message, _emoji_text(), _emoji_kb())
    else:
        await event.answer(_emoji_text(), reply_markup=_emoji_kb())


@router.callback_query(F.data.in_({"god_em_tog", "god_em_reload"}))
async def emoji_act(callback: CallbackQuery, bot):
    if callback.data == "god_em_tog":
        set_setting("animated_emoji", 0 if emoji.enabled() else 1)
    emoji.load_from_db()
    await emoji.refresh(bot)
    await callback.answer("Готово")
    await safe_edit(callback.message, _emoji_text(), _emoji_kb())


@router.callback_query(F.data == "god_em_sets")
async def emoji_sets(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.ext_edit)
    await state.update_data(kind="emoji_sets")
    await callback.answer()
    await callback.message.answer("Отправь имена наборов через запятую, например:\n"
                                  "<code>tgiosicons,tgmacicons</code>")


# ---------- цели по друзьям ----------
def _goals_view():
    goals = list_goals()
    lines = [f"{'✅' if g['active'] else '⛔'} {g['friends']} друзей → <b>{g['reward']} NC</b>" for g in goals]
    rows = [[(f"{g['friends']} друзей · {g['reward']} NC", f"god_gl_{g['id']}")] for g in goals]
    rows += [[("➕ Новая цель", "god_gl_new")], [("⚙️ Опыт и «активный друг»", "god_cfg_xp")], back_row()]
    return ("🎯 <b>Цели по друзьям</b>\n\nБонус выдаётся один раз, когда число активных друзей "
            "(смотрят контент) достигает цели.\n\n" + ("\n".join(lines) or "Целей нет."), kb(rows))


@router.callback_query(F.data == "god_goals")
async def goals_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await safe_edit(callback.message, *_goals_view())


@router.callback_query(F.data == "god_gl_new")
async def goal_new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.ext_edit)
    await state.update_data(kind="goal_new")
    await callback.answer()
    await callback.message.answer("Новая цель: <code>друзей награда</code>, например <code>20 500</code>")


@router.callback_query(F.data.regexp(r"^god_gl_\d+$"))
async def goal_view(callback: CallbackQuery):
    gid = int(callback.data.rsplit("_", 1)[1])
    g = next((x for x in list_goals() if x["id"] == gid), None)
    await callback.answer()
    if not g:
        return
    await safe_edit(callback.message, f"🎯 {g['friends']} друзей → <b>{g['reward']} NC</b> · "
                    f"{'вкл' if g['active'] else 'выкл'}",
                    kb([[("🔁 Вкл/выкл", f"god_glt_{gid}"), ("✏️ Награда", f"god_gle_{gid}")],
                        [("🗑 Удалить", f"god_gld_{gid}")], back_row("god_goals")]))


@router.callback_query(F.data.regexp(r"^god_gl[tde]_\d+$"))
async def goal_act(callback: CallbackQuery, state: FSMContext):
    act, gid = callback.data[6], int(callback.data.rsplit("_", 1)[1])
    g = next((x for x in list_goals() if x["id"] == gid), None)
    if not g:
        await callback.answer()
        return
    if act == "e":
        await state.set_state(S.ext_edit)
        await state.update_data(kind="goal_reward", gid=gid)
        await callback.answer()
        await callback.message.answer("Новая награда в NC (число):")
        return
    if act == "t":
        update_goal(gid, active=0 if g["active"] else 1)
    else:
        delete_goal(gid)
    audit(callback, "goal", str(gid), act)
    await callback.answer("Готово")
    await safe_edit(callback.message, *_goals_view())


# ---------- общий приём текста ----------
@router.message(S.ext_edit, F.text)
async def ext_text(message: Message, state: FSMContext):
    d = await state.get_data()
    kind, raw = d.get("kind"), message.text.strip()
    if raw.startswith("/"):
        await state.clear()
        await message.answer("Отменено.")
        return
    if kind == "event":
        if await _evf_save(message, d):
            await state.clear()
        return
    if kind == "emoji_sets":
        names = ",".join(x.strip().lstrip("@").split("/")[-1] for x in raw.split(",") if x.strip())
        set_setting("emoji_sets", names)
        await state.clear()
        await message.answer("✅ Сохранено. Нажми «Перезагрузить» в разделе эмодзи.", reply_markup=_emoji_kb())
        return
    try:
        if kind == "goal_new":
            a, b = raw.split()
            add_goal(int(a), int(b))
        elif kind == "goal_reward":
            update_goal(d["gid"], reward=int(raw))
        else:
            await state.clear()
            return
    except Exception:
        await message.answer("⚠️ Неверный формат.")
        return
    await state.clear()
    await message.answer(*[_goals_view()[0]], reply_markup=_goals_view()[1])
