"""GOD PANEL: статистика модераторов, экспорт CSV, сообщение пользователю, серия в карточке."""
import csv
import io

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from config import OWNER_IDS
from database.db import conn_ctx, get_user, utcnow, DT_FMT
from handlers.admin.base import S, audit, back_row, new_router, pager
from handlers.common import esc, kb, safe_edit
from services import botpool

router = new_router()
PAGE = 8


# ---------- модераторы ----------

def _since(days):
    from datetime import timedelta
    return (utcnow() - timedelta(days=days)).strftime(DT_FMT) if days else "0000"


@router.callback_query(F.data.regexp(r"^god_mods_(1|7|30|0)$"))
async def mods(callback: CallbackQuery):
    days = int(callback.data.rsplit("_", 1)[1])
    cut = _since(days)
    with conn_ctx() as c:
        rows = c.execute("""
            SELECT admin_id,
              SUM(action IN ('content:approve') OR (action = 'bulk:approve')) AS ap,
              SUM(action IN ('content:reject') OR (action = 'bulk:reject')) AS rj,
              SUM(action IN ('content:hide','content:delete')) AS hd,
              COUNT(*) AS total
            FROM admin_logs WHERE created_at >= ? AND (action LIKE 'content:%' OR action LIKE 'bulk:%')
            GROUP BY admin_id ORDER BY total DESC LIMIT 15""", (cut,)).fetchall()
    lines = []
    for r in rows:
        u = get_user(r["admin_id"]) or {}
        name = esc(u.get("first_name") or str(r["admin_id"]))
        lines.append(f"<b>{name}</b> · <code>{r['admin_id']}</code>\n"
                     f"   ✅ {r['ap'] or 0} · ❌ {r['rj'] or 0} · 🙈 {r['hd'] or 0} · всего {r['total']}")
    labels = {1: "сутки", 7: "7 дней", 30: "30 дней", 0: "всё время"}
    period = [(("• " if d == days else "") + labels[d], f"god_mods_{d}") for d in (1, 7, 30, 0)]
    btns = [[(f"🧾 Журнал: {(get_user(r['admin_id']) or {}).get('first_name') or r['admin_id']}"[:40],
              f"god_logf_{r['admin_id']}_0")] for r in rows[:6]]
    await callback.answer()
    await safe_edit(callback.message,
                    f"🛡 <b>Модераторы · {labels[days]}</b>\n\n" + ("\n\n".join(lines) or "Действий пока нет."),
                    kb([period, *btns, back_row("god_home_2")]))


@router.callback_query(F.data.regexp(r"^god_logf_\d+_\d+$"))
async def log_by_admin(callback: CallbackQuery):
    _, _, aid, page = callback.data.split("_")
    page = int(page)
    with conn_ctx() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM admin_logs WHERE admin_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
            (int(aid), PAGE + 1, page * PAGE))]
    lines = [f"<i>{r['created_at'][5:16]}</i> {esc(r['action'])} {esc(r.get('target') or '')} "
             f"{esc((r['details'] or '')[:50])}" for r in rows[:PAGE]]
    nav = pager(f"god_logf_{aid}_", page, len(rows) > PAGE)
    await callback.answer()
    await safe_edit(callback.message, f"🧾 <b>Действия</b> <code>{aid}</code>\n\n" + ("\n".join(lines) or "Пусто."),
                    kb(([nav] if nav else []) + [back_row("god_mods_7")]))


# ---------- экспорт ----------

@router.callback_query(F.data == "god_exp")
async def export_home(callback: CallbackQuery):
    await callback.answer()
    if callback.from_user.id not in OWNER_IDS:
        return await callback.message.answer("🔒 Экспорт доступен только владельцам.")
    await safe_edit(callback.message,
                    "📤 <b>Экспорт данных (CSV)</b>\n\nФайлы приходят сюда, в личку. В них реальные данные — храни аккуратно.",
                    kb([[("👥 Пользователи", "god_exp_users"), ("📒 Финансы", "god_exp_ledger")],
                        [("📥 Материалы", "god_exp_content"), ("🧾 Журнал действий", "god_exp_logs")],
                        back_row("god_home_3")]))


_QUERIES = {
    "users": ("users", "SELECT user_id, username, first_name, lang, coins, photos_viewed, videos_viewed, xp, "
                       "registered_at, last_seen, bot_blocked FROM users ORDER BY user_id"),
    "ledger": ("ledger", "SELECT id, user_id, amount, balance_after, kind, reason, created_at FROM economy_transactions "
                         "ORDER BY id DESC LIMIT 50000"),
    "content": ("content", "SELECT id, file_type, owner_id, status, created_at, approved_at, storage_message_id "
                           "FROM content ORDER BY id"),
    "logs": ("admin_logs", "SELECT id, admin_id, action, target, details, result, created_at FROM admin_logs "
                           "ORDER BY id DESC LIMIT 20000"),
}


@router.callback_query(F.data.regexp(r"^god_exp_(users|ledger|content|logs)$"))
async def export_file(callback: CallbackQuery):
    kind = callback.data.rsplit("_", 1)[1]
    if callback.from_user.id not in OWNER_IDS:
        return await callback.answer("Только владельцы.", show_alert=True)
    name, sql = _QUERIES[kind]
    try:
        with conn_ctx() as c:
            cur = c.execute(sql)
            cols = [d[0] for d in cur.description]
            data = cur.fetchall()
    except Exception as error:
        return await callback.answer(f"Не удалось: {str(error)[:150]}", show_alert=True)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    w.writerows([list(r) for r in data])
    audit(callback, "export", kind, f"{len(data)} rows")
    await callback.answer()
    await callback.message.answer_document(
        BufferedInputFile(("﻿" + buf.getvalue()).encode("utf-8"), filename=f"nexora_{name}_{utcnow():%Y%m%d}.csv"),
        caption=f"📤 {name}: {len(data)} строк")


# ---------- написать пользователю ----------

@router.callback_query(F.data.regexp(r"^god_ua_(dm|dma)_\d+$"))
async def dm_start(callback: CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    mode = parts[2]                      # dm — просто от бота, dma — с подписью «от администрации»
    uid = int(parts[3])
    await state.set_state(S.dm_text)
    await state.update_data(uid=uid, mode=mode)
    await callback.answer()
    how = ("так, будто пишет сам бот — без подписи" if mode == "dm"
           else "с подписью «Сообщение от администрации»")
    await callback.message.answer(f"✉️ Напиши сообщение для <code>{uid}</code>: бот отправит его {how}.\n"
                                  f"/cancel — отмена")


@router.message(S.dm_text, F.text)
async def dm_send(message: Message, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    text = message.html_text
    if d.get("mode") == "dma":
        text = f"✉️ <b>Сообщение от администрации</b>\n\n{text}"
    ok = await botpool.notify_user(d["uid"], text)
    audit(message, "dm_user", f"user:{d['uid']}", message.text[:80],
          "ok" if ok is not False else "не доставлено")
    await message.answer("✅ Отправлено." if ok is not False else "⚠️ Не удалось доставить (пользователь мог остановить бота).")


# ---------- серия ----------

@router.callback_query(F.data.regexp(r"^god_ua_streakreset_\d+$"))
async def streak_reset(callback: CallbackQuery):
    uid = int(callback.data.rsplit("_", 1)[1])
    with conn_ctx() as c:
        c.execute("UPDATE user_streak SET streak = 0 WHERE user_id = ?", (uid,))
    from database import streaks
    streaks._SEEN.pop(uid, None)
    audit(callback, "streak_reset", f"user:{uid}")
    await callback.answer("Серия обнулена", show_alert=True)


# ---------- центр здоровья ----------

async def health_report():
    """Сводка состояния для владельца: группа, права, очередь, зеркала, БД, бэкапы."""
    import os
    from datetime import datetime
    from aiogram import Bot  # noqa: F401
    from config import DB_NAME
    from database.db import get_setting
    lines = ["🩺 <b>Центр здоровья</b>", ""]
    chat = int(get_setting("mod_chat_id") or 0)
    primary = botpool.primary()
    if not chat:
        lines.append("❌ Группа модерации не задана (/setmod в группе)")
    elif primary:
        try:
            me = await primary.me()
            m = await primary.get_chat_member(chat, me.id)
            rights = "админ" if m.status in ("administrator", "creator") else f"⚠️ {m.status}"
            lines.append(f"✅ Группа модерации: <code>{chat}</code> · бот: {rights}")
            if m.status == "administrator" and not getattr(m, "can_delete_messages", True):
                lines.append("⚠️ У бота нет права удалять сообщения")
        except Exception as e:
            lines.append(f"❌ Группа недоступна: {esc(str(e)[:80])}")
    with conn_ctx() as c:
        q = c.execute("SELECT file_type, COUNT(*) n FROM content WHERE status='pending' GROUP BY file_type").fetchall()
        old = c.execute("SELECT MIN(created_at) m FROM content WHERE status='pending'").fetchone()["m"]
        try:                     # mod_dirty создаётся по требованию — проверяем аккуратно (PostgreSQL тоже)
            dirty = c.execute("SELECT COUNT(*) n FROM mod_dirty").fetchone()["n"]
        except Exception:
            dirty = 0
        pb = c.execute("SELECT status, COUNT(*) n FROM partner_bots WHERE status!='deleted' GROUP BY status").fetchall()
        users = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
    pend = {r["file_type"]: r["n"] for r in q}
    age = ""
    if old:
        try:
            h = (datetime.utcnow() - datetime.strptime(str(old)[:19], DT_FMT)).total_seconds() / 3600
            age = f" · старейший {h:.0f} ч" + (" ⚠️" if h > 24 else "")
        except ValueError:
            pass
    lines.append(f"📥 Очередь: фото {pend.get('photo', 0)}, видео {pend.get('video', 0)}{age}")
    if dirty:
        lines.append(f"⚠️ Не обновлены в группе: {dirty} (нужна синхронизация)")
    lines.append("🪞 Зеркала: " + (", ".join(f"{r['status']} {r['n']}" for r in pb) or "нет"))
    lines.append(f"👥 Пользователей: {users}")
    try:
        lines.append(f"💾 База: {os.path.getsize(DB_NAME) / 1048576:.1f} МБ")
    except OSError:
        pass
    lines.append(f"🧠 Память-снимок: {'есть' if get_setting('memory_msg_id') else 'ещё не создан'}")
    from services.version import VERSION
    lines.append(f"🏷 Версия: v{VERSION}")
    return "\n".join(lines)


@router.callback_query(F.data == "god_health")
async def health_cb(callback: CallbackQuery):
    if callback.from_user.id not in OWNER_IDS:
        return await callback.answer()
    await callback.answer()
    await safe_edit(callback.message, await health_report(),
                    kb([[("🔄 Обновить", "god_health")], back_row()]))


@router.message(F.text == "/health")
async def health_cmd(message: Message):
    if message.from_user.id in OWNER_IDS and message.chat.type == "private":
        await message.answer(await health_report())
