import asyncio

from aiogram import F
from aiogram.types import CallbackQuery

from database.content import (
    content_without_storage,
    count_content,
    count_reported,
    dismiss_reports,
    get_content,
    list_content,
    list_reported,
    set_content_refs,
)
from database.db import get_setting, set_setting
from handlers.admin.base import PAGE, audit, back_row, new_router, pager
from handlers.common import esc, kb, safe_edit
from services.moderation import mod_caption, mod_keyboard, send_to_moderation

router = new_router()
_backfill_running = False


@router.callback_query(F.data == "god_content")
async def content_home(callback: CallbackQuery):
    await callback.answer()
    mod = int(get_setting("mod_chat_id") or 0)
    no_store = len(content_without_storage(10000))
    await safe_edit(
        callback.message,
        "📥 <b>Контент</b>\n\n"
        f"⏳ На модерации: <b>{count_content('pending')}</b>\n"
        f"✅ Одобрено: <b>{count_content('approved')}</b>\n"
        f"🙈 Скрыто: <b>{count_content('hidden')}</b>\n"
        f"❌ Отклонено: <b>{count_content('rejected')}</b>\n"
        f"🚩 С жалобами: <b>{count_reported()}</b>\n\n"
        f"📥 Группа модерации: <code>{mod or 'не задана'}</code>\n"
        f"💾 Материалов без копии в группе-хранилище: <b>{no_store}</b>",
        kb([[("⏳ Очередь модерации", "god_cq_pending_0"), ("🚩 Жалобы", "god_cr_0")],
            [("✅ Одобренные", "god_cq_approved_0"), ("🙈 Скрытые", "god_cq_hidden_0")],
            [("📨 Переслать очередь в группу", "god_c_resend"),
             ("💾 Скопировать в хранилище", "god_c_backfill")],
            [("⚡ Массовые действия", "god_bulk"), ("🔄 Сверить сообщения", "god_c_sync")],
            [(f"🚩 Жалобы у пользователей: {'ВКЛ ✅' if get_setting('reports_enabled') else 'ВЫКЛ ⛔'}", "god_c_rtoggle")],
            [(f"🤖 Автомодерация: {AUTO_LABEL[auto_mode_value()]}", "god_c_auto")],
            [(f"🔕 Писать авторам об отклонении: {'ВКЛ' if get_setting('reject_notify') else 'ВЫКЛ'}", "god_c_rnotify")],
            [("👥 Группы модерации и архива", "god_groups")],
            [("👮 Админы группы", "god_syncadmins")],
            back_row()]))


@router.callback_query(F.data.regexp(r"^god_cq_\w+_\d+$"))
async def queue(callback: CallbackQuery):
    _, _, status, page = callback.data.split("_")
    page = int(page)
    items = list_content(status=status, limit=PAGE + 1, offset=page * PAGE)
    await callback.answer()
    lines = [f"#{i['id']} · {'📸' if i['file_type'] == 'photo' else '🎬'} · автор <code>{i['owner_id']}</code>"
             for i in items[:PAGE]]
    rows = [[(f"👁 #{i['id']}", f"god_cv_{i['id']}")] for i in items[:PAGE]]
    nav = pager(f"god_cq_{status}_", page, len(items) > PAGE)
    await safe_edit(callback.message, f"📥 <b>{status}</b>\n\n" + ("\n".join(lines) or "Пусто."),
                    kb(rows + ([nav] if nav else []) + [back_row("god_content")]))


@router.callback_query(F.data.regexp(r"^god_cv_\d+$"))
async def view(callback: CallbackQuery, bot):
    item = get_content(int(callback.data.rsplit("_", 1)[1]))
    if not item:
        await callback.answer("Не найден", show_alert=True)
        return
    await callback.answer()
    kw = dict(chat_id=callback.message.chat.id, caption=mod_caption(item, item["status"]),
              reply_markup=mod_keyboard(item["id"], item["status"]))
    if item["file_type"] == "photo":
        await bot.send_photo(photo=item["file_id"], **kw)
    else:
        await bot.send_video(video=item["file_id"], **kw)


@router.callback_query(F.data == "god_c_resend")
async def resend(callback: CallbackQuery, bot):
    items = list_content(status="pending", limit=200)
    if not items:
        await callback.answer("Очередь пуста", show_alert=True)
        return
    await callback.answer("Отправляю…")
    sent = 0
    group = int(get_setting("mod_chat_id") or 0) < 0
    for it in reversed(items):
        if await send_to_moderation(bot, it):
            sent += 1
        await asyncio.sleep(3.2 if group else 0.1)      # лимит Telegram: 20 сообщений/мин в группу
    audit(callback, "resend_queue", details=f"{sent}/{len(items)}")
    await callback.message.answer(f"✅ Отправлено на модерацию: {sent} из {len(items)}.")


@router.callback_query(F.data == "god_c_backfill")
async def backfill(callback: CallbackQuery, bot):
    global _backfill_running
    chat = int(get_setting("mod_chat_id") or 0)
    if chat >= 0:
        await callback.answer("Сначала задай группу (Настройки → Группа модерации).", show_alert=True)
        return
    if _backfill_running:
        await callback.answer("Уже выполняется.", show_alert=True)
        return
    items = [i for i in content_without_storage(500) if i["status"] in ("approved", "hidden")
             and i.get("file_bot_id") in (None, bot.id)]
    await callback.answer()
    await callback.message.answer(
        f"💾 Копирую {len(items)} материалов в группу (около {len(items) * 3 // 60 + 1} мин). "
        "Эти копии нужны, чтобы зеркала могли показывать контент.")
    _backfill_running = True

    async def job():
        global _backfill_running
        ok = 0
        try:
            for it in items:
                try:
                    kw = dict(chat_id=chat, caption=mod_caption(it, it["status"]),
                              reply_markup=mod_keyboard(it["id"], it["status"]))
                    m = await (bot.send_photo(photo=it["file_id"], **kw) if it["file_type"] == "photo"
                               else bot.send_video(video=it["file_id"], **kw))
                    set_content_refs(it["id"], storage_chat_id=chat, storage_message_id=m.message_id,
                                     mod_chat_id=chat, mod_message_id=m.message_id)
                    ok += 1
                except Exception as e:
                    print(f"[NEXORA] backfill #{it['id']}: {e}")
                await asyncio.sleep(3.2)
        finally:
            _backfill_running = False
            audit(callback, "backfill_storage", details=f"{ok}/{len(items)}")
            await callback.message.answer(f"✅ Скопировано в хранилище: {ok} из {len(items)}.")

    asyncio.create_task(job())


# ---------- жалобы ----------

@router.callback_query(F.data.regexp(r"^god_cr_\d+$"))
async def reports(callback: CallbackQuery):
    page = int(callback.data.rsplit("_", 1)[1])
    items = list_reported(PAGE + 1, page * PAGE)
    await callback.answer()
    rows = [[(f"#{i['id']} · жалоб {i['reports']} · {i['status']}", f"god_cvr_{i['id']}")]
            for i in items[:PAGE]]
    nav = pager("god_cr_", page, len(items) > PAGE)
    await safe_edit(callback.message, "🚩 <b>Жалобы на контент</b>" + ("" if rows else "\n\nЖалоб нет."),
                    kb(rows + ([nav] if nav else []) + [back_row("god_content")]))


@router.callback_query(F.data.regexp(r"^god_cvr_\d+$"))
async def report_view(callback: CallbackQuery, bot):
    item = get_content(int(callback.data.rsplit("_", 1)[1]))
    if not item:
        await callback.answer("Не найден", show_alert=True)
        return
    await callback.answer()
    kw = dict(chat_id=callback.message.chat.id, caption=mod_caption(item, item["status"]),
              reply_markup=kb([[("🙈 Скрыть", f"hide_{item['id']}"), ("🗑 Удалить", f"delete_{item['id']}")],
                               [("✔️ Отклонить жалобы", f"god_crd_{item['id']}")]]))
    if item["file_type"] == "photo":
        await bot.send_photo(photo=item["file_id"], **kw)
    else:
        await bot.send_video(video=item["file_id"], **kw)


@router.callback_query(F.data.regexp(r"^god_crd_\d+$"))
async def report_dismiss(callback: CallbackQuery):
    n = dismiss_reports(int(callback.data.rsplit("_", 1)[1]))
    audit(callback, "reports_dismiss", f"content:{callback.data.rsplit('_', 1)[1]}", str(n))
    await callback.answer(f"Жалоб закрыто: {n}", show_alert=True)


# ---------- жалобы: включить/выключить ----------

@router.callback_query(F.data == "god_c_rtoggle")
async def reports_toggle(callback: CallbackQuery):
    new = 0 if get_setting("reports_enabled") else 1
    set_setting("reports_enabled", new)
    audit(callback, "setting", "reports_enabled", str(new))
    await callback.answer("Жалобы включены" if new else "Жалобы выключены: кнопка пропала у пользователей")
    await content_home(callback)


# ---------- массовые действия ----------

_KIND = {"all": "всё", "photo": "фото", "video": "видео"}
_bulk_running = False


@router.callback_query(F.data == "god_bulk")
async def bulk_home(callback: CallbackQuery):
    from database.content import pending_ids, reported_ids
    await callback.answer()
    pend = {k: len(pending_ids(None if k == "all" else k)) for k in _KIND}
    rows = [
        [(f"✅ Принять: всё ({pend['all']})", "god_bk_approve_all")],
        [(f"✅ Фото ({pend['photo']})", "god_bk_approve_photo"), (f"✅ Видео ({pend['video']})", "god_bk_approve_video")],
        [(f"❌ Отклонить: всё ({pend['all']})", "god_bk_reject_all")],
        [(f"❌ Фото ({pend['photo']})", "god_bk_reject_photo"), (f"❌ Видео ({pend['video']})", "god_bk_reject_video")],
        [(f"🚩 Принять все жалобы ({len(reported_ids())})", "god_bk_rep_accept")],
        [("✔️ Отклонить все жалобы", "god_bk_rep_dismiss")],
        back_row("god_content")]
    await safe_edit(callback.message,
                    "⚡ <b>Массовые действия</b>\n\n"
                    "Действуют на материалы, которые сейчас на модерации. Статусы меняются сразу, "
                    "сообщения в группе обновляются следом (из-за лимитов Telegram ~3 сек на сообщение).\n\n"
                    "🚩 <b>Принять жалобы</b> — материалы с жалобами скрываются (можно вернуть).\n"
                    "✔️ <b>Отклонить жалобы</b> — жалобы закрываются, материалы остаются.", kb(rows))


@router.callback_query(F.data.regexp(r"^god_bk_(approve|reject)_(all|photo|video)$"))
async def bulk_confirm(callback: CallbackQuery):
    from database.content import pending_ids
    _, _, action, kind = callback.data.split("_")
    n = len(pending_ids(None if kind == "all" else kind))
    await callback.answer()
    if not n:
        return await callback.message.answer("На модерации нет таких материалов.")
    verb = "Принять" if action == "approve" else "Отклонить (и убрать из группы)"
    await safe_edit(callback.message, f"{verb}: <b>{_KIND[kind]}</b> — {n} шт.?",
                    kb([[("✅ Да", f"god_bky_{action}_{kind}"), ("✖️ Отмена", "god_bulk")]]))


@router.callback_query(F.data.regexp(r"^god_bky_(approve|reject)_(all|photo|video)$"))
async def bulk_run(callback: CallbackQuery, bot):
    global _bulk_running
    from database.content import pending_ids
    from services import moderation
    _, _, action, kind = callback.data.split("_")
    if _bulk_running:
        return await callback.answer("Массовое действие уже идёт.", show_alert=True)
    ids = pending_ids(None if kind == "all" else kind)
    await callback.answer()
    await safe_edit(callback.message, f"⏳ Обрабатываю {len(ids)} материалов… Итог пришлю сюда.",
                    kb([back_row("god_content")]))
    _bulk_running = True
    chat_id, name, uid = callback.message.chat.id, callback.from_user.full_name, callback.from_user.id

    async def job():
        global _bulk_running
        try:
            async def done(ok, skipped):
                await bot.send_message(chat_id, f"✅ Готово: {'принято' if action == 'approve' else 'отклонено'} "
                                                f"<b>{ok}</b>, пропущено {skipped}.")
            await moderation.bulk(bot, action, ids, uid, name, report=done)
        finally:
            _bulk_running = False

    audit(callback, f"bulk_{action}", kind, str(len(ids)))
    asyncio.create_task(job())


@router.callback_query(F.data.in_({"god_bk_rep_accept", "god_bk_rep_dismiss"}))
async def bulk_reports_confirm(callback: CallbackQuery):
    from database.content import reported_ids
    n = len(reported_ids())
    await callback.answer()
    if not n:
        return await callback.message.answer("Жалоб нет.")
    accept = callback.data.endswith("accept")
    await safe_edit(callback.message,
                    (f"🚩 Принять жалобы: скрыть {n} материалов?" if accept
                     else f"✔️ Отклонить жалобы на {n} материалов (материалы остаются)?"),
                    kb([[("✅ Да", "god_bky_rep_accept" if accept else "god_bky_rep_dismiss"),
                         ("✖️ Отмена", "god_bulk")]]))


@router.callback_query(F.data.in_({"god_bky_rep_accept", "god_bky_rep_dismiss"}))
async def bulk_reports_run(callback: CallbackQuery, bot):
    global _bulk_running
    from database.content import close_reports, reported_ids
    from services import moderation
    ids = reported_ids()
    accept = callback.data.endswith("accept")
    if _bulk_running:
        return await callback.answer("Массовое действие уже идёт.", show_alert=True)
    await callback.answer()
    if not accept:
        n = close_reports(ids, "dismissed")
        audit(callback, "bulk_reports_dismiss", details=str(n))
        return await safe_edit(callback.message, f"✔️ Жалоб закрыто: {n}. Материалы остались.",
                               kb([back_row("god_content")]))
    close_reports(ids, "accepted")
    await safe_edit(callback.message, f"⏳ Скрываю {len(ids)} материалов…", kb([back_row("god_content")]))
    _bulk_running = True
    chat_id, name, uid = callback.message.chat.id, callback.from_user.full_name, callback.from_user.id

    async def job():
        global _bulk_running
        try:
            async def done(ok, skipped):
                await bot.send_message(chat_id, f"✅ Жалобы приняты: скрыто <b>{ok}</b>, пропущено {skipped} "
                                                "(уже скрыто/удалено).")
            await moderation.bulk(bot, "hide", ids, uid, name, report=done)
        finally:
            _bulk_running = False

    audit(callback, "bulk_reports_accept", details=str(len(ids)))
    asyncio.create_task(job())


@router.callback_query(F.data == "god_c_sync")
async def sync_messages(callback: CallbackQuery, bot):
    from services import moderation
    await callback.answer("Сверяю последние 60 сообщений — это пара минут", show_alert=True)

    async def job():
        n = await moderation.resync_recent(bot)
        await bot.send_message(callback.message.chat.id, f"🔄 Сверка завершена: актуально {n} сообщений.")
    asyncio.create_task(job())


AUTO_LABEL = {"off": "выкл", "accept": "принимать всё", "reject": "отклонять всё"}


def auto_mode_value():
    m = str(get_setting("auto_moderation") or "off")
    return m if m in AUTO_LABEL else "off"


@router.callback_query(F.data == "god_c_auto")
async def auto_toggle(callback: CallbackQuery):
    from database.db import set_setting
    new = {"off": "accept", "accept": "reject", "reject": "off"}[auto_mode_value()]
    set_setting("auto_moderation", new)
    audit(callback, "setting", "auto_moderation", new)
    await content_home(callback)


@router.callback_query(F.data == "god_c_rnotify")
async def rnotify_toggle(callback: CallbackQuery):
    from database.db import set_setting
    new = 0 if get_setting("reject_notify") else 1
    set_setting("reject_notify", new)
    audit(callback, "setting", "reject_notify", str(new))
    await content_home(callback)
