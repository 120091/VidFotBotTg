"""Просмотр, загрузка и модерация контента."""
import asyncio
import io
import time

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from config import ADMIN_IDS
from database.content import (
    add_upload_draft,
    begin_view,
    clear_upload_drafts,
    confirm_view,
    fail_view,
    finish_upload_drafts,
    free_views_status,
    get_content,
    get_upload_draft_count,
    get_view_price,
    moderate_content,
    report_content,
)
from database.db import (
    add_admin_log,
    get_setting,
    get_upload_mode,
    get_user,
    set_upload_mode,
    vip_info,
)
from handlers.common import esc, is_admin, kb, menu_btn, throttled
from services import botpool
from services.i18n import t
from services.moderation import mod_caption, mod_keyboard, mod_targets
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from services.stickers import send_sticker

router = Router()
_last_album = {}


# ==================================================
# ПРОСМОТР
# ==================================================

def watch_markup(uid, lang):
    fv = free_views_status(uid)
    free_mode = is_admin(uid) and bool(get_setting("admins_free"))

    def label(ft):
        price = get_view_price(ft)
        left = fv["photos_left"] if ft == "photo" else fv["videos_left"]
        if free_mode:
            return t(lang, f"btn_watch_{ft}", price=0)
        if left > 0:
            return t(lang, f"btn_watch_{ft}_free", left=left)
        return t(lang, f"btn_watch_{ft}", price=price)

    return kb([[(label("video"), "watch_video")], [(label("photo"), "watch_photo")]])


@router.message(menu_btn("btn_watch"))
async def watch_menu(message: Message, lang: str, state):
    await state.clear()
    if not get_setting("view_enabled") and not is_admin(message.from_user.id):
        await message.answer(t(lang, "view_off"))
        return
    uid = message.from_user.id
    from handlers.common import role_badge
    role = role_badge(uid)
    text = t(lang, "watch_choose", balance="∞" if role else (get_user(uid) or {}).get("coins", 0))
    if role:
        text += "\n" + role
    await message.answer(text, reply_markup=watch_markup(uid, lang))


class PartnerUnavailable(Exception):
    pass


async def partner_send(bot, chat_id, item, caption, markup, protect):
    """Партнёрский бот не состоит в группе: файл берём через основной бот и кэшируем его file_id."""
    from aiogram.types import BufferedInputFile
    from database import partners as P
    fid = P.cached_file(bot.id, item["id"])
    kind = item["file_type"]
    group = int(get_setting("mod_chat_id") or 0)
    row = P.get_bot(bot.id) or {}
    if row.get("in_group") and group and item.get("storage_message_id") and item.get("storage_chat_id") == group:
        try:
            return await bot.copy_message(chat_id, group, item["storage_message_id"], caption=caption,
                                          reply_markup=markup, protect_content=protect)
        except Exception as e:
            if "not found" not in str(e).lower() and "chat" not in str(e).lower():
                raise
            P.set_in_group(bot.id, False)   # бота выгнали из группы — дальше через кэш
    if not fid:
        main = botpool.primary()
        if not main or item.get("file_bot_id") not in (None, main.id):
            raise PartnerUnavailable("нет файла для основного бота")
        f = await main.get_file(item["file_id"])
        if (f.file_size or 0) > 20 * 1024 * 1024:
            raise PartnerUnavailable("файл больше 20 МБ")
        buf = io.BytesIO()
        await main.download_file(f.file_path, buf)
        up = BufferedInputFile(buf.getvalue(), "v.mp4" if kind == "video" else "p.jpg")
        send = bot.send_photo if kind == "photo" else bot.send_video
        msg = await send(chat_id, up, caption=caption, reply_markup=markup, protect_content=protect)
        new = msg.photo[-1].file_id if kind == "photo" else msg.video.file_id
        P.cache_file(bot.id, item["id"], new)
        return msg
    send = bot.send_photo if kind == "photo" else bot.send_video
    return await send(chat_id, fid, caption=caption, reply_markup=markup, protect_content=protect)


async def deliver(bot, chat_id, item, caption, markup, protect):
    """Отправляет материал: напрямую по file_id или копией из группы-хранилища."""
    from database import partners as _partners
    if _partners.get_bot(bot.id):
        return await partner_send(bot, chat_id, item, caption, markup, protect)
    group = int(get_setting("mod_chat_id") or 0)
    if group and item.get("storage_message_id") and item.get("storage_chat_id") == group:
        # группа — источник правды: берём копию оттуда (работает любому боту в группе)
        return await bot.copy_message(chat_id, group, item["storage_message_id"],
                                      caption=caption, reply_markup=markup,
                                      protect_content=protect)
    own = item["file_bot_id"] in (None, bot.id)
    if own:
        if item["file_type"] == "photo":
            return await bot.send_photo(chat_id, item["file_id"], caption=caption,
                                        reply_markup=markup, protect_content=protect)
        return await bot.send_video(chat_id, item["file_id"], caption=caption,
                                    reply_markup=markup, protect_content=protect)
    if item.get("storage_message_id"):
        return await bot.copy_message(chat_id, item["storage_chat_id"],
                                      item["storage_message_id"], caption=caption,
                                      reply_markup=markup, protect_content=protect)
    raise RuntimeError("материал недоступен этому боту")


def viewer_rows(item, uid, lang):
    admin = is_admin(uid)
    rows = [[(t(lang, "btn_next"), f"next_{item['id']}")]]
    if int(get_setting("feat_favs") or 0):
        from database import favs
        on = favs.has(uid, item["id"])
        rows[0].append((("★ " if on else "☆ ") + ("Saved" if lang == "en" and on else
                         "Save" if lang == "en" else "Сохранено" if on else "Сохранить"), f"fav_{item['id']}"))
    if admin:
        rows.append([(t(lang, "btn_hide"), f"hide_{item['id']}"),
                     (t(lang, "btn_delete"), f"delete_{item['id']}")])
    if not admin and item["owner_id"] != uid and get_setting("reports_enabled"):
        rows.append([(t(lang, "btn_report"), f"report_{item['id']}")])
    return rows


async def send_content(bot, chat_id, uid, lang, file_type, _retry=0):
    if not get_setting("view_enabled") and not is_admin(uid):
        await bot.send_message(chat_id, t(lang, "view_off"))
        return
    res = begin_view(uid, file_type, bot.id)
    if not res["ok"]:
        if res["reason"] == "funds":
            await bot.send_message(
                chat_id, t(lang, "no_funds", price=res["price"], balance=res["balance"]),
                reply_markup=kb([[(t(lang, "btn_buy"), "open_buy")]]))
        else:
            await bot.send_message(chat_id, t(lang, "no_content"))
        return

    item = res["item"]
    admin = is_admin(uid)
    if res["mode"] == "free":
        caption = t(lang, "view_free", left=res["free_left"])
    elif res["mode"] == "admin":
        caption = t(lang, "view_admin", id=item["id"])
    else:
        caption = t(lang, "view_paid", price=res["price"], balance=res["balance"])

    rows = viewer_rows(item, uid, lang)

    try:
        await deliver(bot, chat_id, item, caption, kb(rows), protect=not admin)
    except Exception as error:
        print(f"[NEXORA] Ошибка отправки материала #{item['id']}: {error}")
        fail_view(res["view_id"])
        err_l = str(error).lower()
        gone = "message to copy not found" in err_l or "message_id_invalid" in err_l
        if gone and _retry < 3:
            # сообщение удалили из группы — материал больше не существует; берём другой
            moderate_content(item["id"], "delete", 0, "удалён из группы")
            await send_content(bot, chat_id, uid, lang, file_type, _retry + 1)
            return
        await bot.send_message(chat_id, t(lang, "send_failed"))
        return

    for referrer_id, amount, text in confirm_view(res["view_id"]):
        ref = get_user(referrer_id) or {}
        await botpool.notify_user(
            referrer_id, t(ref.get("lang") or "ru", "refs_activity", amount=amount, text=text))


@router.callback_query(F.data.in_({"watch_photo", "watch_video"}))
async def watch_pick(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    await callback.answer()
    if throttled(("watch", uid), 0.7):
        return
    await send_content(bot, callback.message.chat.id, uid, lang, callback.data[6:])


@router.callback_query(F.data.regexp(r"^next_\d+$"))
async def watch_next(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    await callback.answer()
    if throttled(("watch", uid), 0.7):
        return
    item = get_content(int(callback.data[5:]))
    await send_content(bot, callback.message.chat.id, uid, lang,
                       item["file_type"] if item else "photo")


@router.callback_query(F.data == "open_buy")
async def open_buy(callback: CallbackQuery, lang: str):
    from handlers.shop import send_buy_page
    await callback.answer()
    await send_buy_page(callback.message, callback.from_user.id, lang)


# ==================================================
# ЖАЛОБЫ
# ==================================================

@router.callback_query(F.data.regexp(r"^dupshow_\d+$"))
async def dup_show(callback: CallbackQuery, bot):
    if not is_admin(callback.from_user.id):
        return await callback.answer()
    item = get_content(int(callback.data[8:]))
    await callback.answer()
    if not item:
        return await callback.message.answer("Похожий материал уже удалён.")
    from services.moderation import STATUS_LABEL
    try:
        await deliver(bot, callback.message.chat.id, item,
                      f"🔗 Похожий материал #{item['id']} · {STATUS_LABEL.get(item['status'], item['status'])}",
                      None, protect=False)
    except Exception as error:
        await callback.message.answer(f"Не удалось показать: {str(error)[:120]}")


REASONS = {"x": ("🚫 Нарушение", "🚫 Violation"), "d": ("♻️ Дубль", "♻️ Duplicate"),
           "w": ("❓ Не то / плохое качество", "❓ Wrong / low quality")}


@router.callback_query(F.data.regexp(r"^report_\d+$"))
async def report(callback: CallbackQuery, bot, lang: str):
    """Шаг 1: спрашиваем причину (одним нажатием) — модераторам проще."""
    if not get_setting("reports_enabled"):
        await callback.answer(t(lang, "reports_off"), show_alert=True)
        return
    cid = int(callback.data[7:])
    await callback.answer()
    en = lang == "en"
    rows = [[(v[1] if en else v[0], f"rep_{cid}_{k}")] for k, v in REASONS.items()]
    rows.append([("✖️ Cancel" if en else "✖️ Отмена", f"repno_{cid}")])
    try:
        await callback.message.edit_reply_markup(reply_markup=kb(rows))
    except Exception:
        pass


@router.callback_query(F.data.regexp(r"^repno_\d+$"))
async def report_cancel(callback: CallbackQuery, lang: str):
    item = get_content(int(callback.data[6:]))
    await callback.answer()
    if item:
        try:
            await callback.message.edit_reply_markup(
                reply_markup=kb(viewer_rows(item, callback.from_user.id, lang)))
        except Exception:
            pass


def complaint_keyboard(cid, status="pending"):
    """Под жалобой: «Отклонить жалобу» / «Принять жалобу» / «Удалить» (+ обычные кнопки материала)."""
    base = mod_keyboard(cid, status)
    rows = [list(r) for r in (base.inline_keyboard if base else [])]
    rows.append([InlineKeyboardButton(text="✔️ Отклонить жалобу", callback_data=f"crep_no_{cid}"),
                 InlineKeyboardButton(text="🙈 Принять жалобу", callback_data=f"crep_hide_{cid}"),
                 InlineKeyboardButton(text="🗑 Удалить", callback_data=f"crep_del_{cid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.regexp(r"^crep_(no|hide|del)_\d+$"))
async def complaint_action(callback: CallbackQuery, bot, lang: str):
    """Решение по жалобе. Отклонить — любой участник группы; принять (скрыть) и удалить — только админы."""
    from database.content import close_reports
    kind, cid = callback.data[5:].split("_")
    cid = int(cid)
    if not (is_admin(callback.from_user.id) or _in_mod_group(callback)):
        return await callback.answer("⛔ Нет прав.", show_alert=True)
    if kind != "no" and not is_admin(callback.from_user.id):
        return await callback.answer("⛔ Только для админов.", show_alert=True)
    by = callback.from_user.full_name
    if kind == "no":
        close_reports([cid], "dismissed")
        verdict = f"✔️ Жалоба отклонена · {by}"
        await callback.answer("Жалоба отклонена")
    elif kind == "hide":
        close_reports([cid], "accepted")
        await _run(callback, bot, lang, cid, "hide")
        verdict = f"🙈 Жалоба принята, материал скрыт · {by}"
    else:
        close_reports([cid], "accepted")
        await _run(callback, bot, lang, cid, "delete")
        verdict = f"🗑 Жалоба принята, материал удалён · {by}"
    try:
        await callback.message.edit_text((callback.message.html_text or "") + f"\n\n{verdict}", reply_markup=None)
    except Exception:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass


@router.callback_query(F.data.regexp(r"^rep_\d+_[xdw]$"))
async def report_send(callback: CallbackQuery, bot, lang: str):
    if not get_setting("reports_enabled"):
        await callback.answer(t(lang, "reports_off"), show_alert=True)
        return
    _, cid, code = callback.data.split("_")
    cid = int(cid)
    reason = REASONS[code][0]
    new, total = report_content(cid, callback.from_user.id, reason)
    await callback.answer(t(lang, "report_ok" if new else "report_dup"), show_alert=True)
    item = get_content(cid)
    if item:        # возвращаем обычные кнопки (жалобу уже приняли)
        rows = [r for r in viewer_rows(item, callback.from_user.id, lang)
                if not any(str(b[1]).startswith("report_") for b in r)]
        try:
            await callback.message.edit_reply_markup(reply_markup=kb(rows))
        except Exception:
            pass
    if new and item:
        u = callback.from_user
        who = esc(u.full_name) + (f" (@{esc(u.username)})" if u.username else "")
        group = int(get_setting("mod_chat_id") or 0)
        for target in mod_targets():
            reply_to = None
            if target == group and item.get("storage_chat_id") == group:
                reply_to = item.get("storage_message_id") or item.get("mod_message_id")
            try:    # ответом на само сообщение с материалом — видно, на что жалоба
                await bot.send_message(
                    target, t("ru", "complaint_by", cid=cid, who=who, rid=u.id, total=total)
                    + f"\n📌 Причина: <b>{esc(reason)}</b>",
                    reply_to_message_id=reply_to, allow_sending_without_reply=True,
                    reply_markup=complaint_keyboard(cid, item["status"]))
            except Exception:
                pass


# ==================================================
# ЗАГРУЗКА
# ==================================================

def upload_markup(lang):
    return kb([[(t(lang, "btn_upload_finish"), "upload_finish")],
               [(t(lang, "btn_upload_cancel"), "upload_cancel")]])


@router.message(menu_btn("btn_upload"))
async def upload_start(message: Message, lang: str, state):
    await state.clear()
    uid = message.from_user.id
    if not get_setting("upload_enabled") and not is_admin(uid):
        await message.answer(t(lang, "upload_off"))
        return
    set_upload_mode(uid, 1)
    count = get_upload_draft_count(uid)
    await message.answer(
        t(lang, "upload_on", total=count["total"], pr=get_setting("photo_reward"),
          vr=get_setting("video_reward")), reply_markup=upload_markup(lang))


_trust_cache = {}


async def is_trusted(bot, uid):
    """Админ бота или участник группы модерации: их материалы принимаются сразу."""
    if is_admin(uid):
        return True
    chat = int(get_setting("mod_chat_id") or 0)
    if not chat:
        return False
    from services import botpool
    bot = botpool.primary() or bot       # членство проверяем основным ботом: зеркало может быть вне группы
    hit = _trust_cache.get(uid)
    if hit and time.time() - hit[1] < 300:
        return hit[0]
    try:
        m = await bot.get_chat_member(chat, uid)
        ok = m.status in ("creator", "administrator", "member") or \
            (m.status == "restricted" and bool(getattr(m, "is_member", False)))
    except Exception:
        ok = False
    _trust_cache[uid] = (ok, time.time())
    return ok


async def instant_store(message, bot, lang, uid):
    """Принять загруженное сразу и положить в хранилище (без кнопок модерации)."""
    from services.moderation import archive_approved
    submitted, dups = finish_upload_drafts(uid)
    from config import OWNER_IDS
    who = "владелец" if uid in OWNER_IDS else "администратор"
    nick = f" @{message.from_user.username}" if message.from_user.username else ""
    for item in submitted:
        res = moderate_content(item["id"], "approve", uid)
        if res.get("ok"):
            await archive_approved(bot, item["id"], by=f"от {who}{nick} · {uid}")
    if submitted:
        await message.answer("💾 Сохранено в хранилище: " + ", ".join(f"#{i['id']}" for i in submitted))
    elif dups:
        await message.answer("♻️ Такой материал уже есть в базе.")


async def receive_upload(message: Message, bot, lang, file_id, unique_id, file_type):
    uid = message.from_user.id
    from services import similar
    meta = similar.meta_of(message, file_type)
    meta["phash"] = await similar.preview_hash(bot, message, file_type)
    if await is_trusted(bot, uid):
        add_upload_draft(uid, file_id, file_type, unique_id, bot.id, meta)
        group = message.media_group_id
        if group and _last_album.get(uid) == group:
            await asyncio.sleep(0.3)          # альбом: все файлы уже в черновиках
            return
        _last_album[uid] = group
        if group:
            await asyncio.sleep(1.5)           # дождаться остальных файлов альбома
        await instant_store(message, bot, lang, uid)
        return
    if not get_setting("upload_enabled") and not is_admin(uid):
        await message.answer(t(lang, "upload_off"))
        return
    if not get_upload_mode(uid):
        if not is_admin(uid):
            return
        set_upload_mode(uid, 1)
    added = add_upload_draft(uid, file_id, file_type, unique_id, bot.id, meta)
    group = message.media_group_id
    if group and _last_album.get(uid) == group:
        return                    # на альбом отвечаем один раз
    _last_album[uid] = group
    count = get_upload_draft_count(uid)
    await message.answer(
        t(lang, "upload_got" if added else "upload_dup_draft", total=count["total"],
          photos=count["photos"], videos=count["videos"]),
        reply_markup=upload_markup(lang))


@router.message(F.photo, StateFilter(None), F.chat.type == "private")
async def receive_photo(message: Message, bot, lang: str):
    p = message.photo[-1]
    await receive_upload(message, bot, lang, p.file_id, p.file_unique_id, "photo")


@router.message(F.video, StateFilter(None), F.chat.type == "private")
async def receive_video(message: Message, bot, lang: str):
    v = message.video
    await receive_upload(message, bot, lang, v.file_id, v.file_unique_id, "video")


@router.message(F.video_note, StateFilter(None), F.chat.type == "private")
async def receive_video_note(message: Message, bot, lang: str):
    """Кружок превращается в обычное видео (Telegram не даёт отправить кружок как видео по file_id)."""
    vn = message.video_note
    try:
        buf = io.BytesIO()
        await bot.download(vn, destination=buf)
        sent = await bot.send_video(message.chat.id, BufferedInputFile(buf.getvalue(), filename="circle.mp4"),
                                    duration=vn.duration, width=vn.length, height=vn.length)
        v = sent.video
        try:
            await sent.delete()
        except Exception:
            pass
    except Exception as error:
        print(f"[NEXORA] кружок → видео: {error}")
        await message.answer(t(lang, "error"))
        return
    await receive_upload(message, bot, lang, v.file_id, v.file_unique_id, "video")


@router.callback_query(F.data == "upload_cancel")
async def upload_cancel(callback: CallbackQuery, lang: str):
    clear_upload_drafts(callback.from_user.id)
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(t(lang, "upload_cancelled"))


@router.callback_query(F.data == "upload_finish")
async def upload_finish(callback: CallbackQuery, bot, lang: str):
    uid = callback.from_user.id
    if not get_upload_mode(uid):
        await callback.answer(t(lang, "upload_mode_off"), show_alert=True)
        return
    if get_upload_draft_count(uid)["total"] == 0:
        set_upload_mode(uid, 0)
        await callback.answer(t(lang, "upload_empty"), show_alert=True)
        return
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    submitted, dups = finish_upload_drafts(uid)
    await route_submitted(bot, submitted)
    await callback.message.answer(
        t(lang, "upload_done", n=len(submitted),
          dups=t(lang, "upload_dups", n=dups) if dups else ""))


# ==================================================
# МОДЕРАЦИЯ
# ==================================================

_ACTIONS = r"^(approve|reject|hide|restore|delete)_(\d+)$"


def _in_mod_group(callback):
    """Любой участник группы модерации может модерировать там материалы."""
    chat = int(get_setting("mod_chat_id") or 0)
    return bool(chat) and callback.message is not None and callback.message.chat.id == chat


async def _after(callback, bot, content_id, res, action, lang):
    """Обновляет сообщение модерации и уведомляет автора."""
    status = res["status"]
    item = get_content(content_id) or {}
    msg = callback.message
    by = callback.from_user.full_name
    is_mod_msg = msg.chat.type != "private" or is_admin(callback.from_user.id) and \
        item.get("mod_message_id") == msg.message_id
    from services.moderation import mark_dirty, refresh_message
    if is_mod_msg and (msg.photo or msg.video):
        item = dict(item)
        item["mod_chat_id"], item["mod_message_id"] = msg.chat.id, msg.message_id
        ok = await refresh_message(bot, item, by, tries=4)   # при плохой сети повторяет и запоминает
        if not ok:
            mark_dirty(content_id)
    else:
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

    owner = res.get("owner_id")
    if not owner or int(owner) in ADMIN_IDS or int(owner) == callback.from_user.id:
        return
    ou = get_user(owner) or {}
    olang = ou.get("lang") or "ru"
    if action == "approve":
        await botpool.notify_user(
            owner, t(olang, "content_approved", id=content_id, reward=res["reward"]))
        if res["reward"]:
            await send_sticker(bot, owner, "reward")
    elif action == "reject" and get_setting("reject_notify"):
        await botpool.notify_user(owner, t(olang, "content_rejected", id=content_id, reason=""))


@router.callback_query(F.data.regexp(_ACTIONS))
async def moderation(callback: CallbackQuery, bot, lang: str):
    import re
    action, cid = re.match(_ACTIONS, callback.data).groups()
    cid = int(cid)
    uid = callback.from_user.id
    item = get_content(cid)
    if not item:
        await callback.answer("Материал не найден.", show_alert=True)
        return
    admin = is_admin(uid) or _in_mod_group(callback)
    owner_ok = item["owner_id"] == uid and action in ("hide", "restore", "delete") \
        and callback.message.chat.type == "private"
    if not (admin or owner_ok):
        await callback.answer("⛔ Нет прав.", show_alert=True)
        return

    if action == "delete":     # подтверждение перед удалением
        await callback.answer()
        await callback.message.answer(
            t(lang, "confirm_delete", id=cid),
            reply_markup=kb([[(t(lang, "btn_yes"), f"delyes_{cid}"),
                              (t(lang, "btn_no"), "delno")]]))
        return
    await _run(callback, bot, lang, cid, action)


def auto_mode():
    m = str(get_setting("auto_moderation") or "off")
    return m if m in ("accept", "reject") else "off"


async def route_submitted(bot, items):
    """Материалы обычных пользователей по режиму автомодерации (переключатель в админке):
    accept — сразу принять и положить в хранилище, автор получает награду;
    reject — отклонить без показа в группе, автора не беспокоим (если не включено уведомление);
    off — обычная очередь модерации."""
    from database.db import get_user as _get_user
    from services.moderation import archive_approved, send_to_moderation
    mode = auto_mode()
    for item in items:
        if mode == "accept":
            res = moderate_content(item["id"], "approve", 0, "авто-приём")
            if not res.get("ok"):
                continue
            try:
                await archive_approved(bot, item["id"], by="авто-приём")
            except Exception as error:
                print(f"[NEXORA] auto-accept archive #{item['id']}: {error}")
            owner = res.get("owner_id")
            if owner:
                lang_owner = (_get_user(owner) or {}).get("lang") or "ru"
                await botpool.notify_user(owner, t(lang_owner, "content_approved",
                                                   id=item["id"], reward=res.get("reward", 0)))
        elif mode == "reject":
            res = moderate_content(item["id"], "reject", 0, "авто-отклонение")
            if res.get("ok") and get_setting("reject_notify") and res.get("owner_id"):
                lang_owner = (_get_user(res["owner_id"]) or {}).get("lang") or "ru"
                await botpool.notify_user(res["owner_id"], t(lang_owner, "content_rejected", id=item["id"], reason=""))
        else:
            await send_to_moderation(bot, item)


async def _run(callback, bot, lang, cid, action):
    res = moderate_content(cid, action, callback.from_user.id)
    add_admin_log(callback.from_user.id, f"content:{action}", target=f"content:{cid}",
                  result="ok" if res["ok"] else res.get("error", "fail")) \
        if is_admin(callback.from_user.id) or _in_mod_group(callback) else None
    if not res["ok"]:
        # кнопка нажата повторно (часто из-за сбоя сети): сообщение должно показывать настоящий статус
        item = get_content(cid)
        if item and callback.message and (callback.message.photo or callback.message.video):
            from services.moderation import refresh_message
            item = dict(item)
            item["mod_chat_id"], item["mod_message_id"] = callback.message.chat.id, callback.message.message_id
            await refresh_message(bot, item, callback.from_user.full_name)
        try:
            await callback.answer("Уже обработано — обновил сообщение.", show_alert=True)
        except Exception:
            pass
        return
    try:
        await callback.answer({"approve": "✅", "reject": "❌", "hide": t(lang, "content_hidden"),
                           "restore": t(lang, "content_restored"),
                           "delete": t(lang, "content_deleted")}[action])
    except Exception:
        pass          # плохой VPN: ответ на нажатие не дошёл, но дело сделано — идём дальше
    await _after(callback, bot, cid, res, action, lang)      # сначала сообщение — главное для модератора
    if action == "approve":      # копия принятого материала в группе-хранилище
        try:
            from services.moderation import archive_approved
            await archive_approved(bot, cid, by=callback.from_user.full_name)
        except Exception as error:
            print(f"[NEXORA] archive #{cid}: {error}")
    if action in ("reject", "delete"):      # отклонённое сразу убираем из группы
        from services.moderation import purge_from_group
        await purge_from_group(bot, get_content(cid) or {})


@router.callback_query(F.data.regexp(r"^delyes_\d+$"))
async def delete_yes(callback: CallbackQuery, bot, lang: str):
    cid = int(callback.data[7:])
    item = get_content(cid)
    if not item or not (is_admin(callback.from_user.id) or _in_mod_group(callback)
                        or item["owner_id"] == callback.from_user.id):
        await callback.answer("⛔", show_alert=True)
        return
    try:
        await callback.message.delete()
    except Exception:
        pass
    res = moderate_content(cid, "delete", callback.from_user.id)
    if is_admin(callback.from_user.id):
        add_admin_log(callback.from_user.id, "content:delete", target=f"content:{cid}",
                      result="ok" if res["ok"] else res.get("error", "fail"))
    if res["ok"]:
        await callback.answer(t(lang, "content_deleted"))
        from services.moderation import purge_from_group
        if await purge_from_group(bot, item):
            return
        # обновим сообщение модерации, если оно есть
        if item.get("mod_chat_id") and item.get("mod_message_id"):
            try:
                await bot.edit_message_caption(
                    chat_id=item["mod_chat_id"], message_id=item["mod_message_id"],
                    caption=mod_caption(get_content(cid), "deleted", callback.from_user.full_name),
                    reply_markup=None)
            except Exception:
                pass
    else:
        await callback.answer(t(lang, "content_nope"), show_alert=True)


@router.callback_query(F.data == "delno")
async def delete_no(callback: CallbackQuery):
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass
