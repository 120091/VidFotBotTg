"""GOD PANEL: управление играми — статистика (реальный RTP), включение/выключение, подозрительные выигрыши, бан игр."""
from aiogram import F
from aiogram.types import CallbackQuery

from database import games as G
from database.db import conn_ctx, get_setting, set_setting, get_user, utcnow
from handlers.admin.base import audit, back_row, new_router
from handlers.common import esc, kb, safe_edit
from handlers.games import ICONS, ORDER, TITLES

router = new_router()
LABEL = {1: "сутки", 7: "7 дней", 30: "30 дней", 0: "всё время"}


def _onoff(key):
    return "🟢" if G.i(key, 1) else "⛔"


@router.callback_query(F.data.regexp(r"^god_games(_(1|7|30|0))?$"))
async def games_home(callback: CallbackQuery):
    days = int(callback.data.split("_")[2]) if callback.data.count("_") == 2 else 1
    await callback.answer()
    await _render(callback.message, days)


async def _render(message, days):
    st = G.stats(days)
    lines, tot_bet, tot_pay = [], 0, 0
    for g in ORDER:
        r = st.get(g)
        if not r:
            lines.append(f"{_onoff(f'game_{g}_on')} {ICONS[g]} {TITLES[g]} — нет игр")
            continue
        tot_bet += r["bet"] or 0
        tot_pay += r["pay"] or 0
        rtp = (r["pay"] or 0) / r["bet"] * 100 if r["bet"] else 0
        lines.append(f"{_onoff(f'game_{g}_on')} {ICONS[g]} <b>{TITLES[g]}</b>\n"
                     f"    раундов {r['n']} · игроков {r['u']} · ставки {r['bet']} · выплаты {r['pay']} · "
                     f"RTP <b>{rtp:.0f}%</b> · прибыль {(r['bet'] or 0) - (r['pay'] or 0):+d}")
    total_rtp = f"{tot_pay / tot_bet * 100:.1f}%" if tot_bet else "—"
    on = G.i("feat_games", 1)
    mn, mx = G.limits()
    text = (f"🎮 <b>Игры · {LABEL[days]}</b> {'🟢' if on else '⛔ ВЫКЛЮЧЕНЫ'}\n\n" + "\n".join(lines)
            + f"\n\n💹 Всего: ставки {tot_bet} · выплаты {tot_pay} · RTP {total_rtp} · прибыль бота {tot_bet - tot_pay:+d} NC"
            f"\n⚙️ Ставка {mn}–{mx} · комиссия {G.i('game_edge_pct', 6)}% · лимит проигрыша/сутки {G.i('game_daily_loss_cap', 1000)}"
            "\n\n<i>RTP — доля ставок, вернувшаяся игрокам. При малом числе раундов цифра «прыгает» — это нормально.</i>")
    period = [(("• " if d == days else "") + LABEL[d], f"god_games_{d}") for d in (1, 7, 30, 0)]
    toggles = [[(f"{_onoff(f'game_{g}_on')} {ICONS[g]}", f"god_gm_{g}") for g in ORDER[i:i + 5]] for i in (0, 5)]
    await safe_edit(message, text, kb([
        period, *toggles,
        [("⛔ Выключить все" if on else "🟢 Включить все", "god_gm__all"), ("⚙️ Настройки", "god_cfg_games")],
        [("🕵️ Подозрительные игроки", "god_gsus")], back_row("god_home_1")]))


@router.callback_query(F.data.regexp(r"^god_gm_\w*$"))
async def game_toggle(callback: CallbackQuery):
    key = callback.data[len("god_gm_"):]
    if key == "_all":
        set_setting("feat_games", 0 if G.i("feat_games", 1) else 1)
        audit(callback, "games_all", str(G.i("feat_games", 1)))
    elif key in ORDER:
        set_setting(f"game_{key}_on", 0 if G.i(f"game_{key}_on", 1) else 1)
        audit(callback, "game_toggle", key, str(G.i(f"game_{key}_on", 1)))
    await callback.answer("Готово")
    await _render(callback.message, 1)


@router.callback_query(F.data == "god_gsus")
async def suspicious(callback: CallbackQuery):
    from datetime import timedelta
    cut = (utcnow() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    with conn_ctx() as c:
        rows = c.execute("""SELECT user_id, COUNT(*) n, SUM(bet) bet, SUM(payout) pay, SUM(payout-bet) net
                            FROM game_rounds WHERE status != 'open' AND created_at >= ?
                            GROUP BY user_id HAVING n >= 5 ORDER BY net DESC LIMIT 8""", (cut,)).fetchall()
    lines, btns = [], []
    for r in rows:
        u = get_user(r["user_id"]) or {}
        lines.append(f"<b>{esc(u.get('first_name') or r['user_id'])}</b> <code>{r['user_id']}</code>\n"
                     f"   раундов {r['n']} · ставки {r['bet']} · выплаты {r['pay']} · выигрыш <b>{r['net']:+d}</b>")
        btns.append([(f"{'🔓' if G.banned(r['user_id']) else '🚫'} {r['user_id']}", f"god_gban_{r['user_id']}")])
    await callback.answer()
    await safe_edit(callback.message, "🕵️ <b>Лидеры по выигрышу за 7 дней</b> (от 5 раундов)\n\n"
                    + ("\n\n".join(lines) or "Пока нет данных.")
                    + "\n\n<i>Крупный плюс — не доказательство нарушения (бывает везение), но повод посмотреть на аккаунт: "
                      "рефералы, время регистрации, источники NC.</i>",
                    kb([*btns, back_row("god_games")]))


@router.callback_query(F.data.regexp(r"^god_gban_\d+$"))
async def game_ban(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    now = not G.banned(uid)
    G.set_ban(uid, now, "админ")
    audit(callback, "game_ban" if now else "game_unban", f"user:{uid}")
    await callback.answer("Игры отключены для пользователя" if now else "Игры снова доступны", show_alert=True)
