"""🎮 Игры на NC. Эмодзи-игры используют встроенные «кубики» Telegram (результат определяет сервер Telegram —
подделать нельзя), остальные считает бот криптостойким генератором. Ставка списывается ДО броска."""
import asyncio
import json
import math
import secrets
from collections import defaultdict

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from database import games as G
from database.db import get_setting, get_user
from handlers.common import esc, kb, menu_btn, safe_edit
from services.features import is_on

router = Router(name="games")
_RNG = secrets.SystemRandom()
_LOCKS = defaultdict(asyncio.Lock)

# ключ: (эмодзи, название, всего значений, анимация сек, [(подпись, значения)])
EMOJI = {
    "dice": ("🎲", "Кубик-угадайка", 6, 3.6, [(f"🎲 Число {n}", {n}) for n in range(1, 7)]),
    "darts": ("🎯", "Дартс «В яблочко»", 6, 3.6, [("🎯 Яблочко (6)", {6}), ("🔥 Ближе к центру (4–6)", {4, 5, 6}), ("💨 Промах (1)", {1})]),
    "hoops": ("🏀", "Баскет «Трёхочковый»", 5, 4.6, [("🏀 Попал (4–5)", {4, 5}), ("🙈 Мимо (1–3)", {1, 2, 3})]),
    "goal": ("⚽", "Пенальти", 5, 4.6, [("⚽ Гол (3–5)", {3, 4, 5}), ("🥅 Не гол (1–2)", {1, 2})]),
    "bowling": ("🎳", "Боулинг «Страйк»", 6, 3.8, [("🎳 Страйк (6)", {6}), ("💥 Почти (5–6)", {5, 6}), ("🕳 Мимо (1)", {1})]),
}
TITLES = {**{k: v[1] for k, v in EMOJI.items()}, "duel": "Дуэль кубиков", "slots": "Слоты «Семёрки»",
          "coin": "Орёл или решка «Удвой»", "cards": "Карты «Выше-ниже»", "mines": "Минное поле «Сапёр»"}
ICONS = {**{k: v[0] for k, v in EMOJI.items()}, "duel": "⚔️", "slots": "🎰", "coin": "🪙", "cards": "🃏", "mines": "💣"}
ORDER = ["dice", "darts", "hoops", "goal", "bowling", "duel", "slots", "coin", "cards", "mines"]

# слоты: относительные множители при RTP 0.9375 (масштабируются настройкой комиссии)
SLOT_BASE_RTP = 0.9375
SLOT_SYMS = ["BAR", "🍇", "🍋", "7️⃣"]


def _m(x):
    return f"{x:g}" if x == int(x) else f"{x:.2f}".rstrip("0").rstrip(".")


def _reasons(code, uid):
    mn, mx = G.limits()
    left = G.left_today(uid)
    return {
        "off": "Игры сейчас отключены.", "game_off": "Эта игра сейчас отключена.",
        "banned": "Для тебя игры отключены.", "bet_range": f"Ставка — от {mn} до {mx} NC.",
        "open": "У тебя есть незавершённая игра — доиграй её.", "cooldown": "Не так быстро 🙂 — секундочку.",
        "daily_cap": f"Дневной лимит проигрыша исчерпан (осталось {left} NC). Отдохни — завтра лимит обновится.",
        "funds": "Не хватает NC на ставку.",
    }.get(code, "Не получилось начать игру.")


def _chips(game, bet):
    mn, mx = G.limits()
    vals = sorted({v for v in (mn, 50, 100, 250, 500, 1000, mx) if mn <= v <= mx})[:5]
    return [[((f"● {v}" if v == bet else str(v)), f"gb_{game}_{v}") for v in vals]]


def _balance(uid):
    """Баланс для показа. У владельцев и админов его нет — у них всё бесплатно."""
    from handlers.common import role_badge
    if role_badge(uid):
        return "∞"
    return (get_user(uid) or {}).get("coins", 0)


def _opts(game):
    """[(callback_opt, подпись, вероятность)] для игр с выбором исхода."""
    if game in EMOJI:
        total, opts = EMOJI[game][2], EMOJI[game][4]
        return [(str(i), lab, len(vals) / total) for i, (lab, vals) in enumerate(opts)]
    if game == "duel":
        return [("0", "⚔️ Бросить кубики", 15 / 36)]
    if game == "slots":
        return [("0", "🎰 Крутить", None)]
    if game == "coin":
        return [("0", "🦅 Орёл", .5), ("1", "🪙 Решка", .5)]
    if game == "cards":
        return [("0", "🃏 Тянуть карту", None)]
    if game == "mines":
        return [("1", "💣 1 мина", None), ("2", "💣💣 2 мины", None), ("3", "💣×3 мины", None)]
    return []


def _duel_mult():
    # выигрыш при p=15/36, ничья (6/36) возвращает ставку: RTP = p*m + 6/36 = 1-edge
    return max(1.1, round(((1 - G.edge()) - 6 / 36) / (15 / 36), 2))


def _slot_mults():
    f = (1 - G.edge()) / SLOT_BASE_RTP
    return {"jackpot": round(18 * f, 2), "triple": round(8 * f, 2), "pair": round(0.5 * f, 2)}


def _rules(game):
    mn, mx = G.limits()
    if game in EMOJI:
        return "Выбери исход — бот бросит анимацию Telegram. Угадал — получаешь ставку × множитель."
    return {
        "duel": f"Ты и бот бросаете по кубику. Твой больше — выигрыш <b>x{_m(_duel_mult())}</b>, ничья — ставка возвращается.",
        "slots": (lambda s: f"Три одинаковых: <b>777 — x{_m(s['jackpot'])}</b>, остальные тройки — <b>x{_m(s['triple'])}</b>. "
                            f"Две одинаковых — возврат <b>x{_m(s['pair'])}</b>.")(_slot_mults()),
        "coin": "Угадай сторону монеты — <b>x{}</b>. Потом можно забрать или рискнуть и удвоить снова (до 5 раз подряд).".format(_m(G.mult_for(.5))),
        "cards": "Показана карта. Угадай, следующая будет выше или ниже (туз старший, при равенстве — проигрыш). "
                 "Серия угаданных растёт множителем — забери выигрыш, когда захочешь.",
        "mines": "Поле 3×3 с минами. Открывай клетки: каждая безопасная повышает множитель. Мина — проигрыш, "
                 "кнопка «Забрать» фиксирует выигрыш.",
    }[game]


async def _home_text(uid):
    left = G.left_today(uid)
    text = (f"🎮 <b>Игры NEXORA</b>\n\n🪙 Баланс: <u>{_balance(uid)} NC</u>\n"
            "<i>Все игры — на NexCoins. Играй с умом: можно выиграть, а можно проиграть ставку.</i>\n")
    if left is not None:
        text += f"🛡 Лимит проигрыша на сегодня: осталось <b>{left} NC</b>\n"
    tops = G.top_wins(3)
    if tops:
        text += "\n🏆 <b>Крупные выигрыши дня</b>\n" + "\n".join(
            f"{['🥇','🥈','🥉'][k]} {esc(t['first_name'] or '—')} · +{t['win']} NC · {ICONS.get(t['game'], '')}"
            for k, t in enumerate(tops))
    return text


def _home_kb():
    games = [g for g in ORDER if G.i(f"game_{g}_on", 1)]
    buttons = [(f"{ICONS[g]} {TITLES[g]} {ICONS[g]}", f"g_{g}") for g in games]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([("⬅️ Назад", "ui_show")])
    return kb(rows)


async def _show_home(target, uid, edit=False):
    if not is_on("games") or not G.i("feat_games", 1):
        text, markup = "Извините, данная функция сейчас недоступна.", None
    else:
        text, markup = await _home_text(uid), _home_kb()
    if edit:
        await safe_edit(target, text, markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.message(menu_btn("btn_games"))
async def games_menu(message: Message, state=None, bot=None):
    if state:
        await state.clear()
    if bot is not None:
        await _sweep(bot, message.chat.id, message.from_user.id)
    await _show_home(message, message.from_user.id)


@router.callback_query(F.data == "g_home")
async def g_home(callback: CallbackQuery, bot):
    await callback.answer()
    uid = callback.from_user.id
    await _drop(bot, callback.message.chat.id, uid, ("dice",))   # кубик убираем
    _forget(bot.id, uid, "gres")                                 # это сообщение станет меню
    await _show_home(callback.message, uid, edit=True)


def _screen(game, uid):
    bet = G.get_bet(uid)
    p_lines = []
    for _, lab, p in _opts(game):
        if p and game in EMOJI:
            p_lines.append(f"▫️ {lab} — <b>x{_m(G.mult_for(p))}</b>")
    text = (f"{ICONS[game]} <b>{TITLES[game]}</b> {ICONS[game]}\n\n{_rules(game)}\n"
            + ("\n" + "\n".join(p_lines) + "\n" if p_lines else "")
            + f"\n🪙 Баланс: <u>{_balance(uid)} NC</u> · 🎟 Ставка: <b>{bet} NC</b>")
    rows = _chips(game, bet)
    for opt, lab, p in _opts(game):
        shown = lab + (f" · x{_m(G.mult_for(p))}" if (p and game in EMOJI) else "")
        if game == "coin":
            shown = lab + f" · x{_m(G.mult_for(.5))}"
        rows.append([(shown, f"gp_{game}_{opt}")])
    rows.append([("⬅️ К играм", "g_home")])
    return text, kb(rows)


@router.callback_query(F.data.regexp(r"^g_[a-z]+$"))
async def g_open(callback: CallbackQuery):
    game = callback.data[2:]
    if game not in ORDER:
        return await callback.answer()
    await callback.answer()
    if not is_on("games") or not G.i(f"game_{game}_on", 1):
        return await callback.message.answer("Извините, данная функция сейчас недоступна.")
    rd = G.open_round(callback.from_user.id)
    if rd and rd["game"] in ("coin", "cards", "mines"):
        return await _render_ladder(callback.message, rd, edit=True)
    text, markup = _screen(game, callback.from_user.id)
    await safe_edit(callback.message, text, markup)


@router.callback_query(F.data.regexp(r"^gb_[a-z]+_\d+$"))
async def g_bet(callback: CallbackQuery):
    _, game, v = callback.data.split("_")
    G.set_bet(callback.from_user.id, int(v))
    await callback.answer(f"Ставка {G.get_bet(callback.from_user.id)} NC")
    if game in ORDER:
        text, markup = _screen(game, callback.from_user.id)
        await safe_edit(callback.message, text, markup)


def _after_kb(game, opt):
    return kb([[("🔁 Ещё раз", f"gp_{game}_{opt}"), ("🎮 К играм", "g_home")]])


def _balance_line(uid):
    return f"\n🪙 Баланс: <b>{_balance(uid)} NC</b>"


# ---------------- эмодзи-игры ----------------

def _remember(bot_id, uid, kind, mid):
    try:
        from database import ui_state
        ui_state.set_msg(int(bot_id), int(uid), kind, int(mid))
    except Exception:
        pass


def _forget(bot_id, uid, kind):
    try:
        from database import ui_state
        ui_state.pop_msg(int(bot_id), int(uid), kind)
    except Exception:
        pass


async def _drop(bot, chat_id, uid, kinds):
    """Удаляет из чата прошлые сообщения игры (бросок и итог) — остаётся только текущее."""
    from database import ui_state
    for kind in kinds:
        try:
            mid = ui_state.pop_msg(bot.id, uid, kind)
        except Exception:
            continue
        if mid:
            try:
                await bot.delete_message(chat_id, mid)
            except Exception:
                pass


async def _sweep(bot, chat_id, uid):
    """Убирает предыдущий кубик и предыдущий итог — чат не засоряется."""
    await _drop(bot, chat_id, uid, ("dice", "gres"))


async def _drop_screen(message):
    """Убирает экран, с которого нажали кнопку: игра рисуется заново ниже."""
    try:
        await message.delete()
    except Exception:
        pass


async def _roll(bot, chat_id, emoji, wait, uid=None):
    if uid is not None:
        await _sweep(bot, chat_id, uid)          # сначала убираем прошлый бросок
    msg = await bot.send_dice(chat_id, emoji=emoji)
    if uid is not None:
        _remember(bot.id, uid, "dice", msg.message_id)
    await asyncio.sleep(wait)
    return msg


@router.callback_query(F.data.regexp(r"^gp_[a-z]+_\d$"))
async def g_play(callback: CallbackQuery, bot):
    _, game, opt = callback.data.split("_")
    uid = callback.from_user.id
    if game not in ORDER or not is_on("games"):
        return await callback.answer("Недоступно.", show_alert=True)
    async with _LOCKS[uid]:
        bet = G.get_bet(uid)
        state = {"steps": 0, "side": int(opt)} if game == "coin" else None
        rid, why = G.place(uid, game, bet, opt, state)
        if not rid:
            if why == "open":
                rd = G.open_round(uid)
                await callback.answer()
                if rd and rd["game"] in ("coin", "cards", "mines"):
                    return await _render_ladder(callback.message, rd, edit=True)
            return await callback.answer(_reasons(why, uid), show_alert=True)
        await callback.answer()
        try:
            if game in EMOJI:
                await _play_emoji(bot, callback, rid, game, int(opt), bet)
            elif game == "duel":
                await _play_duel(bot, callback, rid, bet)
            elif game == "slots":
                await _play_slots(bot, callback, rid, bet)
            elif game == "coin":
                await _coin_step(callback.message, rid, edit=True, first=True)
            elif game == "cards":
                await _cards_start(callback.message, rid, bet)
            elif game == "mines":
                await _mines_start(callback.message, rid, int(opt))
        except Exception as error:
            print(f"[NEXORA] игра {game} #{rid}: {error}")
            if G.settle(rid, "refund"):
                try:
                    await bot.send_message(uid, "⚠️ Сбой во время игры — ставка возвращена.")
                except Exception:
                    pass


async def _result(bot, chat_id, uid, game, opt, win, bet, payout, mult, detail, reply_to=None):
    if win:
        text = f"🎉 <b>Победа!</b> {detail}\n+<b>{payout - bet} NC</b> (x{_m(mult)})"
    else:
        text = f"😔 <b>Не повезло.</b> {detail}\n−<b>{bet} NC</b>"
    msg = await bot.send_message(chat_id, text + _balance_line(uid), reply_markup=_after_kb(game, opt),
                                 reply_to_message_id=reply_to, allow_sending_without_reply=True)
    _remember(bot.id, uid, "gres", msg.message_id)


async def _lock_screen(message, text):
    try:
        await message.edit_text(text, reply_markup=None)
    except Exception:
        pass


async def _play_emoji(bot, callback, rid, game, opt, bet):
    emoji, title, total, wait, opts = EMOJI[game]
    label, vals = opts[opt]
    chat_id = callback.message.chat.id
    await _drop_screen(callback.message)          # старый экран и прошлая игра убираются
    msg = await _roll(bot, chat_id, emoji, wait, callback.from_user.id)
    value = msg.dice.value
    mult = G.mult_for(len(vals) / total)
    win = value in vals
    payout = int(bet * mult) if win else 0
    G.settle(rid, "won" if win else "lost", payout, mult if win else None)
    await _result(bot, chat_id, callback.from_user.id, game, str(opt), win, bet, payout, mult,
                  f"Выпало: <b>{value}</b>", reply_to=msg.message_id)


async def _play_duel(bot, callback, rid, bet):
    chat_id = callback.message.chat.id
    uid = callback.from_user.id
    await _drop_screen(callback.message)
    mine = await _roll(bot, chat_id, "🎲", 3.6, uid)
    theirs = await _roll(bot, chat_id, "🎲", 3.6, uid)
    a, b = mine.dice.value, theirs.dice.value
    mult = _duel_mult()
    if a == b:
        G.settle(rid, "refund")
        sent = await bot.send_message(chat_id, f"⚔️ <b>Дуэль кубиков</b> ⚔️\n🤝 <b>Ничья</b> {a}:{b} — ставка возвращена."
                                      + _balance_line(uid), reply_markup=_after_kb("duel", "0"))
        _remember(bot.id, uid, "gres", sent.message_id)
        return
    win = a > b
    payout = int(bet * mult) if win else 0
    G.settle(rid, "won" if win else "lost", payout, mult if win else None)
    await _result(bot, chat_id, uid, "duel", "0", win, bet, payout, mult,
                  f"Ты <b>{a}</b> · бот <b>{b}</b>", reply_to=theirs.message_id)


async def _play_slots(bot, callback, rid, bet):
    chat_id = callback.message.chat.id
    await _drop_screen(callback.message)
    msg = await _roll(bot, chat_id, "🎰", 2.4, callback.from_user.id)
    v = msg.dice.value
    reels = [((v - 1) >> (2 * k)) & 3 for k in range(3)]
    shown = " ".join(SLOT_SYMS[r] for r in reels)
    sm = _slot_mults()
    if v == 64:
        mult, kind = sm["jackpot"], "ДЖЕКПОТ 777!"
    elif len(set(reels)) == 1:
        mult, kind = sm["triple"], "Тройка!"
    elif len(set(reels)) == 2:
        mult, kind = sm["pair"], "Пара"
    else:
        mult, kind = 0, ""
    payout = int(bet * mult)
    won = payout > 0
    G.settle(rid, "won" if won else "lost", payout, mult or None)
    uid = callback.from_user.id
    if payout > bet:
        text = f"🎉 <b>{kind}</b> {shown}\n+<b>{payout - bet} NC</b> (x{_m(mult)})"
    elif payout > 0:
        text = f"😐 <b>{kind}</b> {shown}\nВозврат <b>{payout} NC</b> (x{_m(mult)}), итого −{bet - payout}"
    else:
        text = f"😔 <b>Не повезло.</b> {shown}\n−<b>{bet} NC</b>"
    sent = await bot.send_message(chat_id, text + _balance_line(uid), reply_markup=_after_kb("slots", "0"),
                                  reply_to_message_id=msg.message_id, allow_sending_without_reply=True)
    _remember(bot.id, uid, "gres", sent.message_id)


# ---------------- лестничные игры ----------------

def _state(rd):
    return json.loads(rd["state"]) if rd.get("state") else {}


def _cash_btn(rd, mult):
    return [(f"💰 Забрать {int(rd['bet'] * mult)} NC (x{_m(mult)})", f"gc_{rd['id']}_cash")]


async def _render_ladder(message, rd, edit=True):
    g = rd["game"]
    if g == "coin":
        return await _coin_step(message, rd["id"], edit=edit)
    if g == "cards":
        return await _cards_render(message, rd)
    return await _mines_render(message, rd)


async def _send_or_edit(message, text, markup, edit=True):
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=markup)


async def _end_ladder(message, rd, win, payout, mult, detail):
    uid = rd["user_id"]
    G.settle(rd["id"], "cashed" if win else "lost", payout, mult if win else None)
    if win:
        text = f"💰 <b>Выигрыш забран!</b> {detail}\n+<b>{payout - rd['bet']} NC</b> (x{_m(mult)})"
    else:
        text = f"💥 <b>Проигрыш.</b> {detail}\n−<b>{rd['bet']} NC</b>"
    await _send_or_edit(message, text + _balance_line(uid), _after_kb(rd["game"], str(_state(rd).get("side", _state(rd).get("m", 0)))))


# --- монета ---
SIDES = ["🦅 Орёл", "🪙 Решка"]


async def _coin_step(message, rid, edit=True, first=False):
    rd = G.get_round(rid)
    if not rd or rd["status"] != "open":
        return
    st = _state(rd)
    if first:
        await _coin_flip(message, rd, st)
        return
    mult = rd["mult"] or 1
    side = st.get("side", 0)
    await _send_or_edit(message, f"🪙 <b>Орёл или решка</b>\nСерия: <b>{st['steps']}</b> · сейчас x{_m(mult)} = {int(rd['bet'] * mult)} NC\n"
                        "Забрать или рискнуть ещё раз?",
                        kb([_cash_btn(rd, mult), [(f"🎲 Рискнуть: {SIDES[side]} · x{_m(G.mult_for(.5))}", f"gc_{rid}_go")]]), edit)


async def _coin_flip(message, rd, st):
    side = st.get("side", 0)
    res = _RNG.randint(0, 1)
    if res != side:
        return await _end_ladder(message, rd, False, 0, 0, f"Выпало: <b>{SIDES[res]}</b>")
    steps = st["steps"] + 1
    mult = round((rd["mult"] or 1) * G.mult_for(.5), 2) if st["steps"] else G.mult_for(.5)
    st["steps"] = steps
    G.save_state(rd["id"], st, mult)
    rd = G.get_round(rd["id"])
    cap = G.i("game_max_payout", 5000)
    if steps >= 5 or (cap > 0 and rd["bet"] * mult >= cap):
        return await _end_ladder(message, rd, True, int(rd["bet"] * mult), mult, f"Выпало: <b>{SIDES[res]}</b> · серия {steps}")
    await _send_or_edit(message, f"🪙 Выпало: <b>{SIDES[res]}</b> ✅\nСерия: <b>{steps}</b> · сейчас x{_m(mult)} = {int(rd['bet'] * mult)} NC",
                        kb([_cash_btn(rd, mult), [(f"🎲 Рискнуть: {SIDES[side]} · x{_m(G.mult_for(.5))}", f"gc_{rd['id']}_go")]]))


# --- карты ---
RANKS = {11: "J", 12: "Q", 13: "K", 14: "A"}
SUITS = "♠♥♦♣"


def _card(r, s):
    return f"<b>{RANKS.get(r, r)}{SUITS[s]}</b>"


async def _cards_start(message, rid, bet):
    st = {"card": _RNG.randint(2, 14), "suit": _RNG.randint(0, 3), "steps": 0}
    G.save_state(rid, st, 1.0)
    await _cards_render(message, G.get_round(rid))


async def _cards_render(message, rd):
    st = _state(rd)
    r = st["card"]
    mult = rd["mult"] or 1
    p_hi, p_lo = (14 - r) / 13, (r - 2) / 13
    row = []
    if p_hi > 0:
        row.append((f"⬆️ Выше · x{_m(round(G.mult_for(p_hi), 2))}", f"gc_{rd['id']}_h"))
    if p_lo > 0:
        row.append((f"⬇️ Ниже · x{_m(round(G.mult_for(p_lo), 2))}", f"gc_{rd['id']}_l"))
    rows = [row]
    if st["steps"] >= 1:
        rows.insert(0, _cash_btn(rd, mult))
    await _send_or_edit(message, f"🃏 <b>Выше-ниже</b> · ставка {rd['bet']} NC\n\nКарта: {_card(r, st['suit'])}\n"
                        f"Угадано: <b>{st['steps']}</b> · сейчас x{_m(mult)}", kb(rows))


async def _cards_guess(message, rd, higher):
    st = _state(rd)
    r = st["card"]
    nr, ns = _RNG.randint(2, 14), _RNG.randint(0, 3)
    p = (14 - r) / 13 if higher else (r - 2) / 13
    ok = (nr > r) if higher else (nr < r)
    if not ok:
        return await _end_ladder(message, rd, False, 0, 0, f"{_card(r, st['suit'])} → {_card(nr, ns)}")
    mult = round((rd["mult"] or 1) * G.mult_for(p), 2)
    st.update(card=nr, suit=ns, steps=st["steps"] + 1)
    G.save_state(rd["id"], st, mult)
    rd = G.get_round(rd["id"])
    cap = G.i("game_max_payout", 5000)
    if cap > 0 and rd["bet"] * mult >= cap:
        return await _end_ladder(message, rd, True, int(rd["bet"] * mult), mult, f"Лимит выплаты достигнут · {_card(nr, ns)}")
    await _cards_render(message, rd)


# --- сапёр ---
def _mines_mult(m, k):
    x = 1.0
    for j in range(k):
        x *= (9 - j) / (9 - m - j)
    return max(1.0, round(x * (1 - G.edge()), 2))


async def _mines_start(message, rid, m):
    m = m if m in (1, 2, 3) else 2
    st = {"mines": _RNG.sample(range(9), m), "open": [], "m": m, "steps": 0}
    G.save_state(rid, st, 1.0)
    await _mines_render(message, G.get_round(rid))


async def _mines_render(message, rd, reveal=False):
    st = _state(rd)
    rows = []
    for r in range(3):
        row = []
        for c in range(3):
            i = r * 3 + c
            if i in st["open"]:
                row.append(("💎", f"gx_{rd['id']}"))
            elif reveal and i in st["mines"]:
                row.append(("💣", f"gx_{rd['id']}"))
            else:
                row.append(("⬜", f"mn_{rd['id']}_{i}"))
        rows.append(row)
    k, m = st["steps"], st["m"]
    mult = rd["mult"] or 1
    nxt = _mines_mult(m, k + 1)
    if k >= 1:
        rows.append(_cash_btn(rd, mult))
    await _send_or_edit(message, f"💣 <b>Минное поле</b> · мин: {m} · ставка {rd['bet']} NC\n"
                        f"Открыто: <b>{k}</b> · сейчас x{_m(mult)}\nСледующая клетка → x{_m(nxt)}", kb(rows))


@router.callback_query(F.data.regexp(r"^gx_\d+$"))
async def g_noop(callback: CallbackQuery):
    await callback.answer()


@router.callback_query(F.data.regexp(r"^mn_\d+_\d$"))
async def g_mine(callback: CallbackQuery):
    _, rid, cell = callback.data.split("_")
    rd = G.get_round(int(rid))
    if not rd or rd["user_id"] != callback.from_user.id or rd["status"] != "open" or rd["game"] != "mines":
        return await callback.answer("Игра уже закончена.", show_alert=True)
    async with _LOCKS[callback.from_user.id]:
        rd = G.get_round(int(rid))
        if rd["status"] != "open":
            return await callback.answer()
        st, cell = _state(rd), int(cell)
        if cell in st["open"]:
            return await callback.answer()
        await callback.answer()
        if cell in st["mines"]:
            st["open"].append(cell)
            G.save_state(rd["id"], st)
            rd = G.get_round(rd["id"])
            await _mines_render(callback.message, rd, reveal=True)
            return await _end_ladder_msg(callback, rd)
        st["open"].append(cell)
        st["steps"] += 1
        mult = _mines_mult(st["m"], st["steps"])
        G.save_state(rd["id"], st, mult)
        rd = G.get_round(rd["id"])
        cap = G.i("game_max_payout", 5000)
        if st["steps"] >= 9 - st["m"] or (cap > 0 and rd["bet"] * mult >= cap):
            await _mines_render(callback.message, rd, reveal=True)
            payout = int(rd["bet"] * mult)
            G.settle(rd["id"], "cashed", payout, mult)
            return await callback.message.answer(
                f"🏆 <b>Поле очищено!</b> +<b>{payout - rd['bet']} NC</b> (x{_m(mult)})" + _balance_line(rd["user_id"]),
                reply_markup=_after_kb("mines", str(st["m"])))
        await _mines_render(callback.message, rd)


async def _end_ladder_msg(callback, rd):
    G.settle(rd["id"], "lost", 0)
    st = _state(rd)
    await callback.message.answer(f"💥 <b>Мина!</b> −<b>{rd['bet']} NC</b>" + _balance_line(rd["user_id"]),
                                  reply_markup=_after_kb("mines", str(st["m"])))


@router.callback_query(F.data.regexp(r"^gc_\d+_(cash|go|h|l)$"))
async def g_ladder(callback: CallbackQuery):
    _, rid, act = callback.data.split("_")
    uid = callback.from_user.id
    rd = G.get_round(int(rid))
    if not rd or rd["user_id"] != uid or rd["status"] != "open":
        return await callback.answer("Игра уже закончена.", show_alert=True)
    async with _LOCKS[uid]:
        rd = G.get_round(int(rid))
        if rd["status"] != "open":
            return await callback.answer()
        await callback.answer()
        st = _state(rd)
        if act == "cash":
            if st.get("steps", 0) < 1 or not rd.get("mult"):
                return
            payout = int(rd["bet"] * rd["mult"])
            return await _end_ladder(callback.message, rd, True, payout, rd["mult"],
                                     "Хороший момент, чтобы остановиться.")
        if rd["game"] == "coin" and act == "go":
            return await _coin_flip(callback.message, rd, st)
        if rd["game"] == "cards" and act in ("h", "l"):
            return await _cards_guess(callback.message, rd, act == "h")
