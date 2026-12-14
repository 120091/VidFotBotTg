"""Избранное: личные закладки пользователя (не плейлист — просто «сохранить на потом»)."""
from database.db import conn_ctx, now_str


def ensure_schema():
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS user_favs (
            user_id INTEGER NOT NULL, content_id INTEGER NOT NULL, created_at TEXT,
            PRIMARY KEY (user_id, content_id))""")


def has(uid, cid):
    with conn_ctx() as c:
        return c.execute("SELECT 1 FROM user_favs WHERE user_id=? AND content_id=?", (int(uid), int(cid))).fetchone() is not None


def toggle(uid, cid, limit=100):
    """→ True если добавлено, False если убрано, None если достигнут лимит."""
    with conn_ctx() as c:
        if c.execute("SELECT 1 FROM user_favs WHERE user_id=? AND content_id=?", (int(uid), int(cid))).fetchone():
            c.execute("DELETE FROM user_favs WHERE user_id=? AND content_id=?", (int(uid), int(cid)))
            return False
        if c.execute("SELECT COUNT(*) FROM user_favs WHERE user_id=?", (int(uid),)).fetchone()[0] >= limit:
            return None
        c.execute("INSERT INTO user_favs VALUES (?,?,?)", (int(uid), int(cid), now_str()))
        return True


def count(uid):
    with conn_ctx() as c:
        return c.execute("""SELECT COUNT(*) FROM user_favs f JOIN content x ON x.id = f.content_id
                            WHERE f.user_id=? AND x.status='approved'""", (int(uid),)).fetchone()[0]


def page(uid, index):
    """Элемент избранного по номеру (только живые одобренные материалы)."""
    with conn_ctx() as c:
        r = c.execute("""SELECT x.* FROM user_favs f JOIN content x ON x.id = f.content_id
                         WHERE f.user_id=? AND x.status='approved' ORDER BY f.created_at DESC
                         LIMIT 1 OFFSET ?""", (int(uid), int(index))).fetchone()
        return dict(r) if r else None
