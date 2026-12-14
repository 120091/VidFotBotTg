"""Задания: подписка на каналы и задания со скриншотами.

Типы заданий:
  channel — подписка на Telegram-канал/чат.
            check_mode='member'  — награда только после реально подтверждённого
                                   членства (getChatMember);
            check_mode='request' — достаточно поданной заявки на вступление
                                   (заявка «висит», бот её не одобряет) либо
                                   уже подтверждённого членства.
  proof   — пользователь присылает скриншоты, администратор проверяет вручную.

Награда за одно задание выдаётся строго один раз (PRIMARY KEY + леджер).
"""
from database.db import (
    conn_ctx,
    ledger_apply,
    now_str,
    tx,
)

TASK_TYPES = {"channel": "📢 Подписка на канал", "proof": "📸 Задание со скриншотом"}
CHECK_MODES = {
    "member": "Подписка (проверка членства)",
    "request": "Заявка на вступление / подписка",
}


# ==================================================
# ЗАДАНИЯ
# ==================================================

def list_tasks(active_only=True):
    q = "SELECT * FROM dynamic_tasks"
    if active_only:
        q += " WHERE active = 1"
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(q + " ORDER BY task_id")]


def get_task(task_id):
    try:
        task_id = int(task_id)
    except (TypeError, ValueError):
        return None
    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT * FROM dynamic_tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        return dict(row) if row else None


def add_task(title, task_type="channel", chat_id=0, chat_ref="", reward=0,
             description="", check_mode="member", max_completions=0):
    if task_type not in TASK_TYPES:
        raise ValueError("Неизвестный тип задания")
    if check_mode not in CHECK_MODES:
        raise ValueError("Неизвестный режим проверки")
    if int(reward) < 0:
        raise ValueError("Награда не может быть отрицательной")
    with conn_ctx() as conn:
        return conn.execute("""
            INSERT INTO dynamic_tasks
            (title, task_type, chat_id, chat_ref, reward, description,
             check_mode, max_completions, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """, (str(title), task_type, int(chat_id), str(chat_ref or ""), int(reward),
              str(description or ""), check_mode, int(max_completions))).lastrowid


def update_task(task_id, **fields):
    allowed = {"title", "chat_id", "chat_ref", "reward", "description",
               "check_mode", "active", "invite_link", "max_completions"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed and v is not None:
            if k in ("reward", "max_completions") and int(v) < 0:
                raise ValueError("Значение не может быть отрицательным")
            sets.append(f"{k} = ?")
            vals.append(v)
    if not sets:
        return False
    vals.append(int(task_id))
    with conn_ctx() as conn:
        return conn.execute(
            f"UPDATE dynamic_tasks SET {', '.join(sets)} WHERE task_id = ?", vals
        ).rowcount > 0


def delete_task(task_id):
    with conn_ctx() as conn:
        return conn.execute(
            "DELETE FROM dynamic_tasks WHERE task_id = ?", (int(task_id),)
        ).rowcount > 0


def task_stats(task_id):
    with conn_ctx() as conn:
        done = conn.execute("""
            SELECT COUNT(*) AS n, COALESCE(SUM(reward), 0) AS nc
            FROM task_completions WHERE task_id = ?""", (int(task_id),)).fetchone()
        pend = conn.execute("""
            SELECT COUNT(*) AS n FROM task_submissions
            WHERE task_id = ? AND status = 'pending'""", (int(task_id),)).fetchone()
        reqs = 0
        t = conn.execute(
            "SELECT chat_id FROM dynamic_tasks WHERE task_id = ?", (int(task_id),)
        ).fetchone()
        if t and t["chat_id"]:
            reqs = conn.execute(
                "SELECT COUNT(*) AS n FROM task_join_requests WHERE chat_id = ?",
                (t["chat_id"],),
            ).fetchone()["n"]
    return {"completed": done["n"], "paid": done["nc"],
            "pending": pend["n"], "join_requests": reqs}


# ==================================================
# ЗАЯВКИ НА ВСТУПЛЕНИЕ
# ==================================================

def save_join_request(chat_id, user_id):
    with conn_ctx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO task_join_requests (chat_id, user_id) VALUES (?, ?)",
            (int(chat_id), int(user_id)),
        )


def has_join_request(chat_id, user_id):
    with conn_ctx() as conn:
        return conn.execute(
            "SELECT 1 FROM task_join_requests WHERE chat_id = ? AND user_id = ?",
            (int(chat_id), int(user_id)),
        ).fetchone() is not None


def chat_has_task(chat_id):
    with conn_ctx() as conn:
        return conn.execute(
            "SELECT 1 FROM dynamic_tasks WHERE chat_id = ?", (int(chat_id),)
        ).fetchone() is not None


# ==================================================
# ВЫПОЛНЕНИЕ
# ==================================================

def is_task_completed(user_id, task_id):
    with conn_ctx() as conn:
        return conn.execute(
            "SELECT 1 FROM task_completions WHERE user_id = ? AND task_id = ?",
            (int(user_id), int(task_id)),
        ).fetchone() is not None


def completed_task_ids(user_id):
    with conn_ctx() as conn:
        return {r["task_id"] for r in conn.execute(
            "SELECT task_id FROM task_completions WHERE user_id = ?", (int(user_id),))}


def _complete_conn(conn, user_id, task_id):
    """Внутри транзакции. Возвращает награду или None (уже выполнено / нельзя)."""
    task = conn.execute(
        "SELECT * FROM dynamic_tasks WHERE task_id = ?", (int(task_id),)
    ).fetchone()
    if not task or not task["active"]:
        return None
    if task["max_completions"] > 0:
        done = conn.execute(
            "SELECT COUNT(*) AS n FROM task_completions WHERE task_id = ?",
            (int(task_id),),
        ).fetchone()["n"]
        if done >= task["max_completions"]:
            return None
    from database.economy_ext import add_xp, event_effects
    from database.db import scale as _scale
    reward = _scale(int(task["reward"]), event_effects(conn)["task"])
    cur = conn.execute("""
        INSERT OR IGNORE INTO task_completions (user_id, task_id, reward, completed_at)
        VALUES (?, ?, ?, ?)
    """, (int(user_id), int(task_id), reward, now_str()))
    if cur.rowcount != 1:
        return None
    if reward > 0:
        ledger_apply(
            conn, user_id, reward, f"Выполнение задания #{task_id}",
            "task", ref=f"{task_id}:{user_id}",
        )
    add_xp(conn, user_id, "task")
    return reward


def complete_task(user_id, task_id):
    """Начисляет награду один раз. Возвращает сумму или None."""
    with tx() as conn:
        return _complete_conn(conn, user_id, task_id)


# ==================================================
# ЗАДАНИЯ СО СКРИНШОТАМИ
# ==================================================

MAX_PROOF_FILES = 10


def start_submission(task_id, user_id):
    """Возвращает (submission_id, None) или (None, причина)."""
    with tx() as conn:
        task = conn.execute(
            "SELECT * FROM dynamic_tasks WHERE task_id = ?", (int(task_id),)
        ).fetchone()
        if not task or not task["active"] or task["task_type"] != "proof":
            return None, "unavailable"
        if conn.execute(
            "SELECT 1 FROM task_completions WHERE user_id = ? AND task_id = ?",
            (int(user_id), int(task_id)),
        ).fetchone():
            return None, "done"
        row = conn.execute("""
            SELECT id, status FROM task_submissions
            WHERE task_id = ? AND user_id = ? AND status IN ('collecting', 'pending', 'approved')
        """, (int(task_id), int(user_id))).fetchone()
        if row:
            if row["status"] == "collecting":
                return row["id"], None
            return None, row["status"]
        cur = conn.execute(
            "INSERT INTO task_submissions (task_id, user_id, status, created_at) "
            "VALUES (?, ?, 'collecting', ?)", (int(task_id), int(user_id), now_str()),
        )
        return cur.lastrowid, None


def add_submission_file(sub_id, file_id, file_type):
    with tx() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM task_submission_files WHERE submission_id = ?",
            (int(sub_id),),
        ).fetchone()["n"]
        if n >= MAX_PROOF_FILES:
            return None
        conn.execute(
            "INSERT INTO task_submission_files (submission_id, file_id, file_type) VALUES (?, ?, ?)",
            (int(sub_id), file_id, file_type),
        )
        return n + 1


def get_submission(sub_id):
    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT s.*, t.title, t.reward FROM task_submissions s "
            "LEFT JOIN dynamic_tasks t ON t.task_id = s.task_id WHERE s.id = ?",
            (int(sub_id),),
        ).fetchone()
        return dict(row) if row else None


def submission_files(sub_id):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM task_submission_files WHERE submission_id = ? ORDER BY id",
            (int(sub_id),))]


def cancel_submission(sub_id, user_id):
    with conn_ctx() as conn:
        conn.execute(
            "DELETE FROM task_submission_files WHERE submission_id = ? AND EXISTS "
            "(SELECT 1 FROM task_submissions WHERE id = ? AND user_id = ? AND status = 'collecting')",
            (int(sub_id), int(sub_id), int(user_id)),
        )
        conn.execute(
            "DELETE FROM task_submissions WHERE id = ? AND user_id = ? AND status = 'collecting'",
            (int(sub_id), int(user_id)),
        )


def submit_submission(sub_id, user_id):
    """collecting → pending. Возвращает число файлов или 0."""
    with tx() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM task_submission_files WHERE submission_id = ?",
            (int(sub_id),),
        ).fetchone()["n"]
        if n == 0:
            return 0
        cur = conn.execute("""
            UPDATE task_submissions SET status = 'pending', created_at = ?
            WHERE id = ? AND user_id = ? AND status = 'collecting'
        """, (now_str(), int(sub_id), int(user_id)))
        return n if cur.rowcount == 1 else 0


def review_submission(sub_id, reviewer_id, approve, note=""):
    """Проверка заявки. При одобрении награда выдаётся атомарно и один раз."""
    with tx() as conn:
        sub = conn.execute(
            "SELECT * FROM task_submissions WHERE id = ?", (int(sub_id),)
        ).fetchone()
        if not sub:
            return {"ok": False, "error": "not_found"}
        if sub["status"] != "pending":
            return {"ok": False, "error": "bad_state", "status": sub["status"]}
        reward = 0
        if approve:
            res = _complete_conn(conn, sub["user_id"], sub["task_id"])
            if res is None and not conn.execute(
                "SELECT 1 FROM task_completions WHERE user_id = ? AND task_id = ?",
                (sub["user_id"], sub["task_id"]),
            ).fetchone():
                return {"ok": False, "error": "task_unavailable"}
            reward = res or 0
        conn.execute("""
            UPDATE task_submissions SET status = ?, reviewed_by = ?, reviewed_at = ?, note = ?
            WHERE id = ?
        """, ("approved" if approve else "rejected", int(reviewer_id), now_str(),
              str(note or "")[:300], int(sub_id)))
        return {"ok": True, "user_id": sub["user_id"], "task_id": sub["task_id"],
                "reward": reward, "approved": bool(approve)}


def list_submissions(status="pending", limit=10, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT s.*, t.title, u.username, u.first_name FROM task_submissions s
            LEFT JOIN dynamic_tasks t ON t.task_id = s.task_id
            LEFT JOIN users u ON u.user_id = s.user_id
            WHERE s.status = ? ORDER BY s.id DESC LIMIT ? OFFSET ?
        """, (status, int(limit), int(offset)))]


def count_submissions(status="pending"):
    with conn_ctx() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM task_submissions WHERE status = ?", (status,)
        ).fetchone()["n"]


def user_submission_statuses(user_id):
    with conn_ctx() as conn:
        return {r["task_id"]: r["status"] for r in conn.execute("""
            SELECT task_id, status FROM task_submissions WHERE user_id = ?
            AND status IN ('pending', 'approved') """, (int(user_id),))}
