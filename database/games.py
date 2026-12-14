"""Мини-игры на NC: учёт раундов, ставки и выплаты. Все деньги идут через ledger (уникальные ref),
каждый раунд закрывается ровно один раз (UPDATE ... WHERE status='open')."""
import json
import time

from database.db import (InsufficientFunds, conn_ctx, get_setting, get_user, ledger_apply, now_str, tx, utcnow)

KEYS = ("dice", "darts", "hoops", "goal", "bowling", "duel", "slots", "coin", "cards", "mines")
_LAST = {}


def ensure_schema():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS game_rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, game TEXT NOT NULL,
            bet INTEGER NOT NULL, choice TEXT, status TEXT NOT NULL DEFAULT 'open',
            payout INTEGER NOT NULL DEFAULT 0, mult REAL, state TEXT, day TEXT,
            created_at TEXT, closed_at TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_game_user ON game_rounds(user_id, status)")
        c.execute("CREATE TABLE IF NOT EXISTS game_bans (user_id INTEGER PRIMARY KEY, reason TEXT, created_at TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS game_prefs (user_id INTEGER PRIMARY KEY, bet INTEGER)")


def i(key, default):
    v = get_setting(key)
    try:
        return int(v) if v not in (None, "") else default
    except Exception:
        return default


def limits():
    mn = max(1, i("game_min_bet", 10))
    return mn, max(mn, i("game_max_bet", 500))


def edge():
    return max(0, min(50, i("game_edge_pct", 6))) / 100


def mult_for(p):
    """Множитель честной ставки на событие с вероятностью p за вычетом комиссии дома."""
    return max(1.01, round((1 - edge()) / p, 2))


def get_bet(uid):
    mn, mx = limits()
    with conn_ctx() as c:
        r = c.execute("SELECT bet FROM game_prefs WHERE user_id = ?", (int(uid),)).fetchone()
    return min(max(r["bet"] if r and r["bet"] else mn, mn), mx)


def set_bet(uid, bet):
    mn, mx = limits()
    with conn_ctx() as c:
        c.execute("INSERT INTO game_prefs (user_id, bet) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET bet = excluded.bet",
                  (int(uid), min(max(int(bet), mn), mx)))


def banned(uid):
    with conn_ctx() as c:
        return c.execute("SELECT 1 FROM game_bans WHERE user_id = ?", (int(uid),)).fetchone() is not None


def set_ban(uid, flag, reason=""):
    with conn_ctx() as c:
        if flag:
            c.execute("INSERT INTO game_bans VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET reason = excluded.reason, created_at = excluded.created_at", (int(uid), reason, now_str()))
        else:
            c.execute("DELETE FROM game_bans WHERE user_id = ?", (int(uid),))


def lost_today(uid):
    day = utcnow().strftime("%Y-%m-%d")
    with conn_ctx() as c:
        r = c.execute("SELECT COALESCE(SUM(bet - payout),0) FROM game_rounds WHERE user_id=? AND day=?",
                      (int(uid), day)).fetchone()[0]
    return max(0, r)


def left_today(uid):
    cap = i("game_daily_loss_cap", 1000)
    return None if cap <= 0 else max(0, cap - lost_today(uid))


def open_round(uid):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM game_rounds WHERE user_id=? AND status='open' ORDER BY id DESC LIMIT 1",
                      (int(uid),)).fetchone()
        return dict(r) if r else None


def get_round(rid):
    with conn_ctx() as c:
        r = c.execute("SELECT * FROM game_rounds WHERE id = ?", (int(rid),)).fetchone()
        return dict(r) if r else None


def place(uid, game, bet, choice=None, state=None):
    """Списывает ставку и открывает раунд. → (rid, None) или (None, код_причины)."""
    if not i("feat_games", 1):
        return None, "off"
    if not i(f"game_{game}_on", 1):
        return None, "game_off"
    if banned(uid):
        return None, "banned"
    mn, mx = limits()
    if bet < mn or bet > mx:
        return None, "bet_range"
    if open_round(uid):
        return None, "open"
    left = left_today(uid)
    if left is not None and bet > left:
        return None, "daily_cap"
    now = time.monotonic()
    if now - _LAST.get(uid, 0) < i("game_cooldown", 3):
        return None, "cooldown"
    u = get_user(uid)
    if not u or u["coins"] < bet:
        return None, "funds"
    day = utcnow().strftime("%Y-%m-%d")
    try:
        with tx() as conn:
            if conn.execute("SELECT 1 FROM game_rounds WHERE user_id=? AND status='open'", (int(uid),)).fetchone():
                return None, "open"
            cur = conn.execute("""INSERT INTO game_rounds (user_id, game, bet, choice, state, day, created_at)
                                  VALUES (?,?,?,?,?,?,?)""",
                               (int(uid), game, bet, choice, json.dumps(state) if state is not None else None, day, now_str()))
            rid = cur.lastrowid
            ledger_apply(conn, uid, -bet, f"Игра: {game}", "game_bet", ref=f"gbet:{rid}")
    except InsufficientFunds:
        return None, "funds"
    _LAST[uid] = now
    return rid, None


def save_state(rid, state, mult=None):
    with conn_ctx() as c:
        c.execute("UPDATE game_rounds SET state = ?, mult = COALESCE(?, mult) WHERE id = ? AND status = 'open'",
                  (json.dumps(state), mult, int(rid)))


def settle(rid, status, payout=0, mult=None):
    """Закрывает раунд и платит. → True только при первом закрытии (защита от двойной выплаты)."""
    cap = i("game_max_payout", 5000)
    with tx() as conn:
        r = conn.execute("SELECT * FROM game_rounds WHERE id = ?", (int(rid),)).fetchone()
        if not r or r["status"] != "open":
            return False
        payout = int(payout)
        if status in ("won", "cashed") and cap > 0:
            payout = min(payout, max(cap, r["bet"]))
        if status == "lost":
            payout = 0
        if status == "refund":
            payout = r["bet"]
        conn.execute("UPDATE game_rounds SET status=?, payout=?, mult=COALESCE(?, mult), closed_at=? WHERE id=? AND status='open'",
                     (status, payout, mult, now_str(), int(rid)))
        if payout > 0:
            kind = "game_refund" if status == "refund" else "game_win"
            ledger_apply(conn, r["user_id"], payout, f"Игра: {r['game']}", kind, ref=f"gwin:{rid}")
    return True


def recover_stale(minutes=10):
    """Незавершённые раунды (сбой/ушёл) закрываем честно: лестницы — забираем накопленное, остальное — возврат ставки."""
    from datetime import timedelta
    cut = (utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with conn_ctx() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM game_rounds WHERE status='open' AND created_at < ?", (cut,))]
    n = 0
    for r in rows:
        st = json.loads(r["state"]) if r["state"] else {}
        if r["game"] in ("coin", "cards", "mines") and st.get("steps", 0) >= 1 and r.get("mult"):
            ok = settle(r["id"], "cashed", int(r["bet"] * r["mult"]), r["mult"])
        else:
            ok = settle(r["id"], "refund")
        n += 1 if ok else 0
    return n


def stats(days=1):
    from datetime import timedelta
    cut = (utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S") if days else "0000"
    with conn_ctx() as c:
        rows = c.execute("""SELECT game, COUNT(*) n, SUM(bet) bet, SUM(payout) pay, COUNT(DISTINCT user_id) u
                            FROM game_rounds WHERE status != 'open' AND created_at >= ? GROUP BY game""", (cut,)).fetchall()
    return {r["game"]: dict(r) for r in rows}


def top_wins(limit=5):
    day = utcnow().strftime("%Y-%m-%d")
    with conn_ctx() as c:
        return [dict(r) for r in c.execute("""
            SELECT g.user_id, g.game, g.payout - g.bet AS win, u.first_name FROM game_rounds g
            JOIN users u ON u.user_id = g.user_id
            WHERE g.day = ? AND g.status IN ('won','cashed') AND g.payout > g.bet
            ORDER BY win DESC LIMIT ?""", (day, limit))]
