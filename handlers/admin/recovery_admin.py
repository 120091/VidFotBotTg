"""Восстановление контента из группы, синхронизация админов группы, копия базы в группу."""
import html

from aiogram import F
from aiogram.types import CallbackQuery, ChatMemberUpdated

from config import ADMIN_IDS, OWNER_IDS
from database.db import add_extra_admin, get_setting
from handlers.admin.base import audit, new_router
from handlers.common import kb

router = new_router()


@router.my_chat_member()
async def bot_added(event: ChatMemberUpdated, bot):
    """Бота добавили в группу: если это сделал админ — группа становится базой контента сама,
    без команд. Бот тут же начинает работать с её материалами."""
    chat = event.chat
    if chat.type not in ("group", "supergroup"):
        return
    from database import partners as _P
    if _P.get_bot(bot.id):                      # это зеркало, а не основной бот
        if chat.id == int(get_setting("mod_chat_id") or 0):
            _P.set_in_group(bot.id, event.new_chat_member.status in ("member", "administrator"))
        return
    if event.new_chat_member.status not in ("member", "administrator"):
        return
    if event.from_user.id not in ADMIN_IDS:
        return
    current = int(get_setting("mod_chat_id") or 0)
    if current and current != chat.id:
        try:
            await bot.send_message(event.from_user.id,
                                   "ℹ️ Эта группа не стала центром модерации — уже задана другая. "
                                   "Чтобы сменить: GOD PANEL → Настройки → Группа модерации.")
        except Exception:
            pass
        return
    from services import modgroups
    modgroups.attach(chat.id, make_main=True)
    try:
        await bot.send_message(chat.id, "✅ NEXORA подключён: эта группа — архив и модерация. "
                                        "Для удаления отклонённого и работы с кнопками выдай мне права администратора.")
    except Exception:
        pass
    from services import memory
    await memory.connect_group(bot, chat.id, event.from_user.id)


@router.callback_query(F.data == "god_syncadmins")
async def cb_sync(callback: CallbackQuery, bot):
    """Показывает админов группы; владелец сам решает, кого сделать админом бота."""
    await callback.answer()
    group = int(get_setting("mod_chat_id") or 0)
    if callback.from_user.id not in OWNER_IDS:
        await callback.message.answer("⛔ Только владелец.")
        return
    if not group:
        await callback.message.answer("Группа модерации не задана.")
        return
    from config import ADMIN_IDS
    try:
        members = await bot.get_chat_administrators(group)
    except Exception as error:
        await callback.message.answer(f"Не удалось получить список: {html.escape(str(error))}")
        return
    rows, lines = [], []
    for m in members:
        u = m.user
        if u.is_bot:
            continue
        known = u.id in ADMIN_IDS
        lines.append(f"{'✅' if known else '➕'} {html.escape(u.full_name)} · <code>{u.id}</code>"
                     f"{' · создатель' if m.status == 'creator' else ''}")
        if not known:
            rows.append([(f"Сделать админом бота: {u.full_name[:20]}", f"god_syncadd_{u.id}")])
    await callback.message.answer(
        "👥 <b>Администраторы группы</b>\n\n" + "\n".join(lines) +
        "\n\nПрава выдаются только по твоему нажатию — автоматически бот их не раздаёт.",
        reply_markup=kb(rows + [[("🏠 Панель", "god_home")]]))


@router.callback_query(F.data.regexp(r"^god_syncadd_\d+$"))
async def cb_syncadd(callback: CallbackQuery):
    if callback.from_user.id not in OWNER_IDS:
        await callback.answer("⛔", show_alert=True)
        return
    uid = int(callback.data.rsplit("_", 1)[1])
    add_extra_admin(uid, callback.from_user.id)
    audit(callback, "admin_add", target=str(uid), details="из группы")
    await callback.answer("Готово")
    await callback.message.answer(f"✅ <code>{uid}</code> теперь админ бота.")


# ---------------- группы-архивы ----------------

STATUS_ICON = {"ok": "🟢", "no_rights": "🟡", "gone": "🔴", "error": "⚪️"}


@router.callback_query(F.data == "god_groups")
async def groups_home(callback: CallbackQuery, bot):
    await callback.answer()
    from services import modgroups
    st = modgroups.stats()
    lines, rows = [], []
    items = modgroups.all_groups()
    checks = {}
    for cid, is_main in items:
        code, label = await modgroups.check(bot, cid)
        checks[cid] = code
        lines.append(f"{STATUS_ICON.get(code, '⚪️')} <code>{cid}</code> · "
                     f"{'основная' if is_main else 'архив'} · {html.escape(str(label))}"
                     + ("\n   ⚠️ группа не найдена — можно отвязать" if code == "gone" else ""))
    if not items:
        lines.append("Группы не привязаны.")
    rows.append([("🩺 Проверить группы", "god_gcheck")])
    for cid, is_main in items:
        if not is_main:
            rows.append([("⭐ Сделать основной", f"god_gmain_{cid}")])
        rows.append([("🔓 Отвязать", f"god_gdet_{cid}")])
    rows += [[("🧹 Забыть весь контент", "god_gforget")],
             [("🔧 Починить архив в основной группе", "god_gfix")],
             [("📖 Как подключить группу", "god_ghelp")],
             [("⬅️ Назад", "god_more", "primary")]]
    text = ("📥 <b>Группы модерации и архива</b>\n\n"
            + "\n".join(lines)
            + f"\n\n⏳ Ждут проверки: <b>{st['pending']}</b> · ✅ принято: <b>{st['approved']}</b>"
            + (f" · 🚩 жалоб: {st['reports']}" if st.get("reports") else "")
            + (f"\n♻️ Без ссылки на сообщение: <b>{st['lost']}</b> (можно залить заново)" if st.get("lost") else "")
            + "\n\n<i>Принимает и сохраняет материалы всегда основная группа. Дополнительные — тоже "
              "могут присылать файлы, но карточки модерации идут в основную.</i>")
    from handlers.common import kb, safe_edit
    await safe_edit(callback.message, text, kb(rows))


@router.callback_query(F.data == "god_ghelp")
async def groups_help(callback: CallbackQuery):
    await callback.answer()
    from handlers.common import kb, safe_edit
    await safe_edit(
        callback.message,
        "📖 <b>Как подключить группу</b>\n\n"
        "1. Создай группу и добавь туда бота.\n"
        "2. Сделай бота <b>администратором</b> с правом удалять сообщения — "
        "тогда он сможет убирать отклонённое.\n"
        "3. Отправь в группе команду <code>/setmod</code> — группа станет основной.\n"
        "   • <code>/setmod_архив</code> — добавить как дополнительную (материалы тоже принимаются).\n\n"
        "🔓 <b>Отвязка</b> не удаляет файлы из Telegram — бот просто забывает, где они лежали. "
        "После отвязки можно подключить новую группу и залить архив заново.\n\n"
        "⚠️ Если в группе несколько ботов-зеркал, сохраняет и отвечает только основной "
        "(его материалы и попадают в базу).",
        kb([[("⬅️ Назад", "god_groups", "primary")]]))


@router.callback_query(F.data == "god_gcheck")
async def groups_check(callback: CallbackQuery, bot):
    from services import modgroups
    items = modgroups.all_groups()
    if not items:
        await callback.answer("Групп нет", show_alert=True)
        return
    bad = []
    for cid, _ in items:
        code, _label = await modgroups.check(bot, cid)
        if code == "gone":
            bad.append(cid)
    await callback.answer("Проверено")
    if bad:
        from handlers.common import kb, safe_edit
        await safe_edit(callback.message,
                        "🔴 Этих групп больше нет в Telegram — бот не может их видеть:\n"
                        + "\n".join(f"<code>{c}</code>" for c in bad)
                        + "\n\nОтвяжи их, чтобы бот не ждал зря.",
                        kb([[("🔓 Отвязать все пропавшие", "god_gdetgone", "danger")],
                            [("⬅️ Назад", "god_groups", "primary")]]))
    else:
        await groups_home(callback, bot)


@router.callback_query(F.data == "god_gdetgone")
async def groups_detach_gone(callback: CallbackQuery, bot):
    from services import modgroups
    removed = []
    for cid, _ in list(modgroups.all_groups()):
        code, _label = await modgroups.check(bot, cid)
        if code == "gone":
            modgroups.detach(cid)
            modgroups.forget_links(cid)
            removed.append(cid)
    audit(callback, "group_detach_gone", ",".join(str(c) for c in removed))
    await callback.answer(f"Отвязано: {len(removed)}")
    await groups_home(callback, bot)


@router.callback_query(F.data.regexp(r"^god_gmain_-?\d+$"))
async def groups_make_main(callback: CallbackQuery, bot):
    from services import modgroups
    cid = int(callback.data.rsplit("_", 1)[1])
    modgroups.set_main(cid)
    audit(callback, "group_main", str(cid))
    await callback.answer("Теперь это основная группа")
    await groups_home(callback, bot)


@router.callback_query(F.data.regexp(r"^god_gdet_-?\d+$"))
async def groups_detach(callback: CallbackQuery, bot):
    cid = int(callback.data.rsplit("_", 1)[1])
    from handlers.common import kb, safe_edit
    await callback.answer()
    await safe_edit(callback.message,
                    f"🔓 Отвязать группу <code>{cid}</code>?\n\n"
                    "Бот перестанет её знать: карточки модерации туда больше не пойдут, "
                    "материалы в базе останутся, но бот забудет, где они лежали. "
                    "Файлы в Telegram не удаляются.",
                    kb([[("🔓 Да, отвязать", f"god_gdety_{cid}", "danger"),
                         ("✖️ Нет", "god_groups")]]))


@router.callback_query(F.data.regexp(r"^god_gdety_-?\d+$"))
async def groups_detach_yes(callback: CallbackQuery, bot):
    from services import modgroups
    cid = int(callback.data.rsplit("_", 1)[1])
    modgroups.detach(cid)
    modgroups.forget_links(cid)
    audit(callback, "group_detach", str(cid))
    await callback.answer("Отвязано")
    await groups_home(callback, bot)


@router.callback_query(F.data == "god_gforget")
async def groups_forget(callback: CallbackQuery):
    await callback.answer()
    from handlers.common import kb, safe_edit
    await safe_edit(callback.message,
                    "🧹 <b>Забыть весь контент?</b>\n\n"
                    "Все материалы (в очереди, принятые и скрытые) будут мягко удалены из базы, "
                    "жалобы и память очищены. Лента станет пустой, пользователи увидят «пока ничего нет».\n\n"
                    "Файлы в группе Telegram останутся — но бот про них забудет.",
                    kb([[("🧹 Да, забыть всё", "god_gforgety", "danger"),
                         ("✖️ Нет", "god_groups")]]))


@router.callback_query(F.data == "god_gforgety")
async def groups_forget_yes(callback: CallbackQuery, bot):
    from services import modgroups
    n = modgroups.forget_content()
    audit(callback, "content_forget", details=f"{n} материалов")
    await callback.answer("Готово")
    from handlers.common import kb, safe_edit
    await safe_edit(callback.message,
                    f"✅ Забыто. Материалов снято с ленты: <b>{n}</b>.\n\n"
                    "Бот начнёт с чистого листа — можно загружать заново или залить архив.",
                    kb([[("📥 К группам", "god_groups", "primary")]]))


@router.callback_query(F.data == "god_gfix")
async def groups_fix(callback: CallbackQuery, bot):
    """Залить принятые материалы в основную группу заново (если ссылки потерялись)."""
    from services import modgroups, moderation
    main = modgroups.main()
    if not main:
        await callback.answer("Сначала привяжи основную группу", show_alert=True)
        return
    from database.db import conn_ctx
    with conn_ctx() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id FROM content WHERE status = 'approved' "
            "AND (storage_message_id IS NULL OR storage_message_id = 0) ORDER BY id LIMIT 15").fetchall()]
    if not rows:
        await callback.answer("Всё уже на месте — заливать нечего", show_alert=True)
        return
    await callback.answer(f"Заливаю {len(rows)}…")
    ok = 0
    for row in rows:
        try:
            if await moderation.archive_approved(bot, row["id"], by="перезаливка архива", quiet=True):
                ok += 1
        except Exception:
            pass
    audit(callback, "content_refill", details=f"{ok}/{len(rows)}")
    from handlers.common import kb, safe_edit
    await safe_edit(callback.message,
                    f"♻️ Восстановлено в основной группе: <b>{ok}</b> из {len(rows)}.\n"
                    "Остальные — по кнопке ещё раз (лимиты Telegram).",
                    kb([[("🔧 Ещё раз", "god_gfix"), ("⬅️ К группам", "god_groups", "primary")]]))
