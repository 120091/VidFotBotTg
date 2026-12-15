"""Контент: загрузка, модерация, просмотры, бесплатные просмотры.

Принципы:
* Telegram-группа НЕ единственное хранилище: метаданные, статусы, просмотры и
  начисления лежат в базе. Удаление сообщения в группе ничего не ломает.
* «Удалить» = мягкое удаление (status='deleted'); запись и история остаются.
* Награда за одобрение начисляется в той же транзакции, что и смена статуса.
* Просмотр засчитывается только после успешной отправки; при ошибке
  списание/лимит возвращаются.
"""
from datetime import timedelta

from config import ADMIN_IDS, PRIMARY_BOT_ID, VIEW_HISTORY_LIMIT
from database.db import (
    DT_FMT,
    conn_ctx,
    day_key,
    get_setting,
    is_vip,
    ledger_apply,
    now_str,
    scale,
    tx,
    utcnow,
    vip_multipliers,
)
from database.referrals import referral_activity_conn

CONTENT_STATUSES = ("pending", "approved", "rejected", "hidden", "deleted")


# ==================================================
# ЗАГРУЗКА
# ==================================================

def add_upload_draft(user_id, file_id, file_type, file_unique_id=None, bot_id=None, meta=None):
    m = meta or {}
    with conn_ctx() as conn:
        # один и тот же файл в черновик дважды не добавляем
        if file_unique_id and conn.execute(
            "SELECT 1 FROM upload_drafts WHERE user_id = ? AND file_unique_id = ?",
            (int(user_id), file_unique_id),
        ).fetchone():
            return False
        conn.execute("""
            INSERT INTO upload_drafts (user_id, file_id, file_type, file_unique_id, bot_id,
                                       file_size, width, height, duration, phash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (int(user_id), str(file_id), str(file_type), file_unique_id, bot_id,
              m.get("file_size"), m.get("width"), m.get("height"), m.get("duration"), m.get("phash")))
        return True


def get_upload_draft_count(user_id):
    with conn_ctx() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN file_type = 'photo' THEN 1 ELSE 0 END) AS photos,
                   SUM(CASE WHEN file_type = 'video' THEN 1 ELSE 0 END) AS videos
            FROM upload_drafts WHERE user_id = ?
        """, (int(user_id),)).fetchone()
        return {k: int(row[k] or 0) for k in ("total", "photos", "videos")}


def clear_upload_drafts(user_id):
    with conn_ctx() as conn:
        conn.execute("DELETE FROM upload_drafts WHERE user_id = ?", (int(user_id),))
        conn.execute("UPDATE users SET upload_mode = 0 WHERE user_id = ?", (int(user_id),))


def finish_upload_drafts(user_id):
    """Переводит черновики в очередь модерации.

    Возвращает (список принятых материалов, число дубликатов).
    """
    user_id = int(user_id)
    with tx() as conn:
        drafts = conn.execute(
            "SELECT * FROM upload_drafts WHERE user_id = ? ORDER BY id", (user_id,)
        ).fetchall()

        submitted, duplicates = [], 0
        seen = set()

        for d in drafts:
            uid = d["file_unique_id"]
            if uid:
                dup = uid in seen or conn.execute("""
                    SELECT 1 FROM content WHERE file_unique_id = ?
                    AND status NOT IN ('rejected', 'deleted')
                """, (uid,)).fetchone()
                if dup:
                    duplicates += 1
                    continue
                seen.add(uid)

            meta = {k: d[k] for k in ("file_size", "width", "height", "duration", "phash")}
            found = None
            from services import similar
            try:
                found = similar.find(meta, d["file_type"])
            except Exception as error:
                print(f"[NEXORA] проверка повторов: {error}")
            cur = conn.execute("""
                INSERT INTO content (file_id, file_type, owner_id, status,
                                     file_unique_id, created_at, file_bot_id,
                                     file_size, width, height, duration, phash, dup_note, dup_of)
                VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (d["file_id"], d["file_type"], user_id, uid, now_str(),
                  d["bot_id"] or PRIMARY_BOT_ID, meta["file_size"], meta["width"], meta["height"],
                  meta["duration"], meta["phash"], similar.note(found) if found else None,
                  found[0] if found else None))
            submitted.append({
                "id": cur.lastrowid,
                "owner_id": user_id,
                "file_id": d["file_id"],
                "file_type": d["file_type"],
                "bot_id": d["bot_id"] or PRIMARY_BOT_ID,
            })

        conn.execute("DELETE FROM upload_drafts WHERE user_id = ?", (user_id,))
        conn.execute("UPDATE users SET upload_mode = 0 WHERE user_id = ?", (user_id,))
        return submitted, duplicates


def add_group_content(file_id, file_type, owner_id, bot_id=None, file_unique_id=None,
                      meta=None, storage_chat_id=None, storage_message_id=None,
                      moderated_by=None, status="approved"):
    """Материал, отправленный прямо в группу-архив: сразу принят и уже лежит в хранилище.

    Ничего не отправляем заново — ссылка на сообщение в группе и есть хранилище,
    поэтому зеркала могут выдавать файл по file_id этого бота.
    """
    m = meta or {}
    status = status if status in ("pending", "approved", "rejected", "hidden") else "approved"
    with tx() as conn:
        if file_unique_id and conn.execute(
            "SELECT 1 FROM content WHERE file_unique_id = ? AND status NOT IN ('rejected', 'deleted')",
            (file_unique_id,),
        ).fetchone():
            return {"ok": False, "error": "dup"}
        found = None
        from services import similar
        try:
            found = similar.find(m, file_type)
        except Exception as error:
            print(f"[NEXORA] проверка повторов (группа): {error}")
        cur = conn.execute("""
            INSERT INTO content (file_id, file_type, owner_id, status,
                                 file_unique_id, created_at, approved_at, moderated_by,
                                 file_bot_id, file_size, width, height, duration, phash,
                                 dup_note, dup_of, storage_chat_id, storage_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (str(file_id), str(file_type), int(owner_id) if owner_id else None, status,
              file_unique_id, now_str(), now_str() if status == "approved" else None,
              int(moderated_by or owner_id) if owner_id else None,
              bot_id or PRIMARY_BOT_ID, m.get("file_size"), m.get("width"), m.get("height"),
              m.get("duration"), m.get("phash"),
              similar.note(found) if found else None, found[0] if found else None,
              storage_chat_id, storage_message_id))
        return {"ok": True, "id": cur.lastrowid}


def get_content(content_id):
    with conn_ctx() as conn:
        row = conn.execute(
            "SELECT * FROM content WHERE id = ?", (int(content_id),)
        ).fetchone()
        return dict(row) if row else None


def set_content_refs(content_id, storage_chat_id=None, storage_message_id=None,
                     mod_chat_id=None, mod_message_id=None):
    with conn_ctx() as conn:
        conn.execute("""
            UPDATE content SET
              storage_chat_id = COALESCE(?, storage_chat_id),
              storage_message_id = COALESCE(?, storage_message_id),
              mod_chat_id = COALESCE(?, mod_chat_id),
              mod_message_id = COALESCE(?, mod_message_id)
            WHERE id = ?
        """, (storage_chat_id, storage_message_id, mod_chat_id, mod_message_id,
              int(content_id)))


def list_content(status=None, file_type=None, owner_id=None, limit=10, offset=0):
    conds, params = [], []
    if status:
        conds.append("status = ?")
        params.append(status)
    if file_type:
        conds.append("file_type = ?")
        params.append(file_type)
    if owner_id:
        conds.append("owner_id = ?")
        params.append(int(owner_id))
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(
            f"SELECT * FROM content {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, int(limit), int(offset)),
        )]


def count_content(status=None):
    with conn_ctx() as conn:
        if status:
            return conn.execute(
                "SELECT COUNT(*) AS n FROM content WHERE status = ?", (status,)
            ).fetchone()["n"]
        return conn.execute("SELECT COUNT(*) AS n FROM content").fetchone()["n"]


def content_counts():
    """Общие счётчики библиотеки (материалы всех ботов лежат в общей базе)."""
    with conn_ctx() as conn:
        rows = conn.execute("""
            SELECT status, file_type, COUNT(*) AS n FROM content
            WHERE status != 'deleted' GROUP BY status, file_type
        """).fetchall()
    out = {"total": 0, "photo": 0, "video": 0,
           "pending": 0, "approved": 0, "hidden": 0, "rejected": 0}
    for r in rows:
        n = int(r["n"] or 0)
        out["total"] += n
        if r["file_type"] in ("photo", "video"):
            out[r["file_type"]] += n
        if r["status"] in out:
            out[r["status"]] += n
    return out


def content_without_storage(limit=50):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT * FROM content
            WHERE storage_message_id IS NULL AND status IN ('approved', 'pending', 'hidden')
            ORDER BY id LIMIT ?
        """, (int(limit),))]


def get_user_content_stats(user_id):
    with conn_ctx() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS total,
              SUM(CASE WHEN file_type='photo' THEN 1 ELSE 0 END) AS photos,
              SUM(CASE WHEN file_type='video' THEN 1 ELSE 0 END) AS videos,
              SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) AS approved,
              SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending,
              SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected,
              SUM(CASE WHEN status='hidden' THEN 1 ELSE 0 END) AS hidden,
              SUM(CASE WHEN status='approved' AND file_type='photo' THEN 1 ELSE 0 END) AS approved_photos,
              SUM(CASE WHEN status='approved' AND file_type='video' THEN 1 ELSE 0 END) AS approved_videos
            FROM content WHERE owner_id = ?
        """, (int(user_id),)).fetchone()
        return {k: int(row[k] or 0) for k in row.keys()}


# ==================================================
# МОДЕРАЦИЯ
# ==================================================

_TRANSITIONS = {
    "approve": (("pending", "rejected"), "approved"),
    "reject": (("pending",), "rejected"),
    "hide": (("pending", "approved"), "hidden"),
    "restore": (("hidden",), "approved"),
    "delete": (("pending", "approved", "rejected", "hidden"), "deleted"),
}


def moderate_content(content_id, action, moderator_id, reason=None):
    """Единая атомарная точка модерации.

    Возвращает dict: ok, error, status, reward, owner_id, file_type.
    Повторное нажатие кнопки не создаёт повторных наград.
    """
    if action not in _TRANSITIONS:
        return {"ok": False, "error": "bad_action"}
    allowed, new_status = _TRANSITIONS[action]
    if action == "restore":
        new_status = "approved"   # уточняется ниже: ни разу не одобренный материал вернётся в очередь

    with tx() as conn:
        item = conn.execute(
            "SELECT * FROM content WHERE id = ?", (int(content_id),)
        ).fetchone()
        if not item:
            return {"ok": False, "error": "not_found"}
        if item["status"] not in allowed:
            return {"ok": False, "error": "bad_state", "status": item["status"],
                    "owner_id": item["owner_id"], "file_type": item["file_type"]}

        if action == "restore" and not item["approved_at"] and not conn.execute(
                "SELECT 1 FROM economy_transactions WHERE kind = 'content_reward' AND ref = ?",
                (f"content:{content_id}",)).fetchone() and item["owner_id"] is not None \
                and item["file_bot_id"] is not None and item["created_at"]:
            new_status = "pending"   # материал скрыли до проверки — снова на модерацию

        sets = ["status = ?", "moderated_by = ?"]
        params = [new_status, int(moderator_id)]
        if action == "approve":
            sets.append("approved_at = ?")
            params.append(now_str())
        if action in ("reject", "delete") and reason:
            sets.append("reject_reason = ?")
            params.append(str(reason)[:300])
        params.append(int(content_id))

        cur = conn.execute(
            f"UPDATE content SET {', '.join(sets)} WHERE id = ? AND status IN "
            f"({','.join('?' for _ in allowed)})",
            (*params, *allowed),
        )
        if cur.rowcount != 1:
            return {"ok": False, "error": "bad_state"}

        reward = 0
        owner_id = item["owner_id"]
        if action == "approve" and owner_id and int(owner_id) not in ADMIN_IDS:
            owner = conn.execute(
                "SELECT 1 FROM users WHERE user_id = ?", (owner_id,)
            ).fetchone()
            if owner:
                key = "photo_reward" if item["file_type"] == "photo" else "video_reward"
                base = max(0, int(get_setting(key)))
                from database.economy_ext import add_xp, event_effects
                fx = event_effects(conn)
                reward = scale(base, vip_multipliers(owner_id)[0] * fx["photo" if item["file_type"] == "photo" else "video"])
                add_xp(conn, owner_id, "upload_photo" if item["file_type"] == "photo" else "upload_video")
                if reward > 0:
                    done = ledger_apply(
                        conn, owner_id, reward,
                        f"Награда за одобренный материал #{content_id}",
                        "content_reward", ref=f"content:{content_id}",
                    )
                    if done is None:      # награда за этот материал уже выдавалась
                        reward = 0

        return {
            "ok": True, "status": new_status, "reward": reward,
            "owner_id": owner_id, "file_type": item["file_type"],
            "storage_chat_id": item["storage_chat_id"],
        }


# ==================================================
# ПРОСМОТРЫ
# ==================================================

def free_views_status(user_id):
    """{'vip': bool, 'photos_left': int, 'videos_left': int, 'photos_limit'...}"""
    vip = is_vip(user_id)
    lim_p = int(get_setting("vip_free_photos_day")) if vip else 0
    lim_v = int(get_setting("vip_free_videos_day")) if vip else 0
    used_p = used_v = 0
    if vip:
        with conn_ctx() as conn:
            row = conn.execute(
                "SELECT photos, videos FROM free_views WHERE user_id = ? AND day = ?",
                (int(user_id), day_key()),
            ).fetchone()
            if row:
                used_p, used_v = row["photos"], row["videos"]
    return {
        "vip": vip,
        "photos_limit": lim_p, "videos_limit": lim_v,
        "photos_left": max(0, lim_p - used_p),
        "videos_left": max(0, lim_v - used_v),
    }


def get_recently_viewed(conn, user_id, file_type):
    rows = conn.execute("""
        SELECT content_id FROM watch_history
        WHERE user_id = ? AND file_type = ? ORDER BY id DESC LIMIT ?
    """, (int(user_id), str(file_type), int(VIEW_HISTORY_LIMIT))).fetchall()
    return [int(r["content_id"]) for r in rows]


def clear_view_history(user_id, file_type):
    with conn_ctx() as conn:
        conn.execute(
            "DELETE FROM watch_history WHERE user_id = ? AND file_type = ?",
            (int(user_id), str(file_type)),
        )


_ITEM_COLS = ("id, file_id, file_type, owner_id, file_bot_id, storage_chat_id, "
              "storage_message_id")


def _pick_item(conn, user_id, file_type, bot_id=None):
    """Случайный одобренный материал, который ещё не показывали недавно.

    Если указан bot_id, берутся только материалы, которые этот бот способен
    отправить: свои (file_id привязан к боту) либо сохранённые в группе-хранилище.
    """
    cond = "file_type = ? AND status = 'approved'"
    base = [file_type]
    if bot_id:
        from database import partners as _partners
        if _partners.get_bot(bot_id):
            # Зеркалам разрешён только архив основной группы, никаких file_id/памяти.
            from database.db import get_setting
            group = int(get_setting("mod_chat_id") or 0)
            if not group:
                return None
            cond += " AND storage_chat_id = ? AND storage_message_id IS NOT NULL"
            base.append(group)
        else:
            cond += (" AND (file_bot_id = ? OR file_bot_id IS NULL "
                     "OR storage_message_id IS NOT NULL)")
            base.append(int(bot_id))

    recent = get_recently_viewed(conn, user_id, file_type)
    q = f"SELECT {_ITEM_COLS} FROM content WHERE {cond}"
    params = list(base)
    if recent:
        q += f" AND id NOT IN ({','.join('?' for _ in recent)})"
        params += recent
    item = conn.execute(q + " ORDER BY RANDOM() LIMIT 1", params).fetchone()
    if item:
        return item
    # всё уже просмотрено — начинаем круг заново, но не повторяем последний
    conn.execute(
        "DELETE FROM watch_history WHERE user_id = ? AND file_type = ?",
        (int(user_id), file_type),
    )
    last = recent[0] if recent else None
    item = None
    if last is not None:
        item = conn.execute(
            f"SELECT {_ITEM_COLS} FROM content WHERE {cond} AND id != ? "
            "ORDER BY RANDOM() LIMIT 1", (*base, last)).fetchone()
    if not item:
        item = conn.execute(
            f"SELECT {_ITEM_COLS} FROM content WHERE {cond} "
            "ORDER BY RANDOM() LIMIT 1", base).fetchone()
    return item


def get_view_price(file_type):
    key = "photo_price" if file_type == "photo" else "video_price"
    return max(0, int(get_setting(key)))


def begin_view(user_id, file_type, bot_id=None):
    """Выбирает материал и атомарно списывает стоимость / бесплатный лимит.

    Результат: dict(ok, item, view_id, mode, price, free_left) или
    dict(ok=False, reason='empty'|'funds', price, balance).
    """
    user_id = int(user_id)
    if file_type not in ("photo", "video"):
        return {"ok": False, "reason": "type"}

    admin_free = user_id in ADMIN_IDS and bool(get_setting("admins_free"))
    vip = is_vip(user_id)
    free_limit = int(get_setting(
        "vip_free_photos_day" if file_type == "photo" else "vip_free_videos_day"
    )) if vip else 0
    price = get_view_price(file_type)
    try:
        from database.economy_ext import event_effects
        disc = event_effects()["discount"]
        if disc:
            price = max(0, price - price * disc // 100)
    except Exception:
        pass
    today = day_key()

    with tx() as conn:
        item = _pick_item(conn, user_id, file_type, bot_id)
        if not item:
            return {"ok": False, "reason": "empty"}

        mode, paid, free_left = "paid", 0, None

        if admin_free:
            mode = "admin"
        else:
            used = 0
            if free_limit > 0:
                row = conn.execute(
                    "SELECT photos, videos FROM free_views WHERE user_id = ? AND day = ?",
                    (user_id, today),
                ).fetchone()
                used = (row["photos"] if file_type == "photo" else row["videos"]) if row else 0

            if free_limit > 0 and used < free_limit:
                mode = "free"
                col = "photos" if file_type == "photo" else "videos"
                conn.execute(
                    "INSERT OR IGNORE INTO free_views (user_id, day) VALUES (?, ?)",
                    (user_id, today),
                )
                conn.execute(
                    f"UPDATE free_views SET {col} = {col} + 1 WHERE user_id = ? AND day = ?",
                    (user_id, today),
                )
                free_left = free_limit - used - 1
            else:
                bal = conn.execute(
                    "SELECT coins FROM users WHERE user_id = ?", (user_id,)
                ).fetchone()
                balance = int(bal["coins"]) if bal else 0
                if balance < price:
                    return {"ok": False, "reason": "funds", "price": price,
                            "balance": balance}
                paid = price
                if free_limit > 0:
                    free_left = 0

        cur = conn.execute("""
            INSERT INTO views_log (user_id, content_id, file_type, paid, mode,
                                   created_at, day)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, item["id"], file_type, paid, mode, now_str(), today))
        view_id = cur.lastrowid

        if paid > 0:
            ledger_apply(
                conn, user_id, -paid, f"Просмотр материала #{item['id']}",
                "view", ref=f"view:{view_id}",
            )

        balance_after = int(conn.execute(
            "SELECT coins FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()["coins"])

        return {
            "ok": True, "item": dict(item), "view_id": view_id, "mode": mode,
            "price": paid, "free_left": free_left, "balance": balance_after,
        }


def confirm_view(view_id):
    """Засчитывает успешный просмотр. Возвращает уведомления для пригласивших."""
    with tx() as conn:
        v = conn.execute(
            "SELECT * FROM views_log WHERE id = ?", (int(view_id),)
        ).fetchone()
        if not v or v["delivered"] or v["refunded"]:
            return []
        conn.execute(
            "UPDATE views_log SET delivered = 1, delivered_at = ? WHERE id = ?",
            (now_str(), int(view_id)),
        )
        col = "photos_viewed" if v["file_type"] == "photo" else "videos_viewed"
        conn.execute(
            f"UPDATE users SET {col} = {col} + 1 WHERE user_id = ?", (v["user_id"],)
        )
        conn.execute("""
            INSERT INTO watch_history (user_id, file_type, content_id) VALUES (?, ?, ?)
        """, (v["user_id"], v["file_type"], v["content_id"]))
        conn.execute("""
            DELETE FROM watch_history WHERE user_id = ? AND file_type = ?
            AND id NOT IN (SELECT id FROM watch_history WHERE user_id = ?
                           AND file_type = ? ORDER BY id DESC LIMIT ?)
        """, (v["user_id"], v["file_type"], v["user_id"], v["file_type"],
              int(VIEW_HISTORY_LIMIT)))
        from database.economy_ext import add_xp, claim_event_bonus
        add_xp(conn, v["user_id"], "view_photo" if v["file_type"] == "photo" else "view_video")
        claim_event_bonus(conn, v["user_id"])
        return referral_activity_conn(conn, v["user_id"])


def fail_view(view_id):
    """Ошибка отправки: возвращаем NC / бесплатный лимит, просмотр не считается."""
    with tx() as conn:
        v = conn.execute(
            "SELECT * FROM views_log WHERE id = ?", (int(view_id),)
        ).fetchone()
        if not v or v["delivered"] or v["refunded"]:
            return False
        conn.execute("UPDATE views_log SET refunded = 1 WHERE id = ?", (int(view_id),))
        if v["paid"] > 0:
            ledger_apply(
                conn, v["user_id"], v["paid"],
                f"Возврат за ошибку отправки (просмотр #{view_id})",
                "refund", ref=f"view:{view_id}",
            )
        if v["mode"] == "free" and v["day"]:
            col = "photos" if v["file_type"] == "photo" else "videos"
            conn.execute(
                f"UPDATE free_views SET {col} = MAX(0, {col} - 1) WHERE user_id = ? AND day = ?",
                (v["user_id"], v["day"]),
            )
        return True


def refund_stale_views(minutes=10):
    """Страховка на случай аварийной остановки между списанием и отправкой."""
    cutoff = (utcnow() - timedelta(minutes=minutes)).strftime(DT_FMT)
    with conn_ctx() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM views_log WHERE delivered = 0 AND refunded = 0 "
            "AND created_at < ?", (cutoff,))]
    return sum(1 for i in ids if fail_view(i))


# ==================================================
# ЖАЛОБЫ НА КОНТЕНТ
# ==================================================

def report_content(content_id, reporter_id, reason=""):
    """Одна жалоба от одного пользователя на материал. Возвращает (new, всего)."""
    with tx() as conn:
        item = conn.execute(
            "SELECT status FROM content WHERE id = ?", (int(content_id),)).fetchone()
        if not item:
            return False, 0
        cur = conn.execute("""
            INSERT OR IGNORE INTO content_reports (content_id, reporter_id, reason, created_at)
            VALUES (?, ?, ?, ?)""", (int(content_id), int(reporter_id),
                                     str(reason)[:200], now_str()))
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM content_reports WHERE content_id = ? "
            "AND status = 'open'", (int(content_id),)).fetchone()["n"]
        return cur.rowcount == 1, total


def list_reported(limit=5, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT c.*, COUNT(r.id) AS reports
            FROM content_reports r JOIN content c ON c.id = r.content_id
            WHERE r.status = 'open' AND c.status != 'deleted'
            GROUP BY c.id ORDER BY reports DESC, c.id DESC LIMIT ? OFFSET ?
        """, (int(limit), int(offset)))]


def count_reported():
    with conn_ctx() as conn:
        return conn.execute("""
            SELECT COUNT(DISTINCT r.content_id) AS n FROM content_reports r
            JOIN content c ON c.id = r.content_id
            WHERE r.status = 'open' AND c.status != 'deleted'""").fetchone()["n"]


def reported_ids():
    with conn_ctx() as conn:
        return [r["content_id"] for r in conn.execute("""
            SELECT DISTINCT r.content_id FROM content_reports r JOIN content c ON c.id = r.content_id
            WHERE r.status = 'open' AND c.status != 'deleted'""")]


def pending_ids(file_type=None):
    with conn_ctx() as conn:
        q, p = "SELECT id FROM content WHERE status = 'pending'", []
        if file_type:
            q += " AND file_type = ?"
            p.append(file_type)
        return [r["id"] for r in conn.execute(q + " ORDER BY id", p)]


def close_reports(content_ids, status):
    with conn_ctx() as conn:
        n = 0
        for cid in content_ids:
            n += conn.execute("UPDATE content_reports SET status = ? WHERE content_id = ? AND status = 'open'",
                              (status, int(cid))).rowcount
        return n


def dismiss_reports(content_id):
    with conn_ctx() as conn:
        return conn.execute(
            "UPDATE content_reports SET status = 'dismissed' WHERE content_id = ? "
            "AND status = 'open'", (int(content_id),)).rowcount


# ==================================================
# ПРОЧЕЕ
# ==================================================

def delete_content_everywhere_ids(owner_id):
    with conn_ctx() as conn:
        return [r["id"] for r in conn.execute(
            "SELECT id FROM content WHERE owner_id = ?", (int(owner_id),))]
