"""Служебные сообщения бота, которые надо прибирать за собой.

Сейчас используется для игр: кубик/слот/дуэль — отдельные сообщения, которые копятся
в чате. Мы помним id последнего такого сообщения на пользователя и стираем его при
следующем броске или при выходе из игр.
"""
from database.db import conn_ctx, now_str


def set_msg(bot_id, user_id, kind, message_id):
    with conn_ctx() as c:
        c.execute("""INSERT INTO bot_ui_state (bot_id, user_id, kind, message_id, updated_at)
                     VALUES (?,?,?,?,?)
                     ON CONFLICT(bot_id, user_id, kind)
                     DO UPDATE SET message_id = excluded.message_id, updated_at = excluded.updated_at""",
                  (int(bot_id), int(user_id), str(kind), int(message_id), now_str()))


def get_msg(bot_id, user_id, kind):
    with conn_ctx() as c:
        r = c.execute("SELECT message_id FROM bot_ui_state WHERE bot_id = ? AND user_id = ? AND kind = ?",
                      (int(bot_id), int(user_id), str(kind))).fetchone()
        return int(r["message_id"]) if r else None


def pop_msg(bot_id, user_id, kind):
    """Забирает id и забывает его (чтобы дважды не удалять)."""
    mid = get_msg(bot_id, user_id, kind)
    if mid:
        with conn_ctx() as c:
            c.execute("DELETE FROM bot_ui_state WHERE bot_id = ? AND user_id = ? AND kind = ?",
                      (int(bot_id), int(user_id), str(kind)))
    return mid
