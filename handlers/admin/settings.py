"""Универсальный редактор настроек + раздел «Настройки» (бэкап, стикеры, журнал)."""
from pathlib import Path

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from database.db import (
    backup_all,
    get_admin_logs,
    get_setting,
    ledger_totals,
    set_setting,
    get_total_coins,
    finance_journal,
)
from handlers.admin.base import PAGE, S, audit, back_row, new_router, pager
from handlers.common import esc, kb, safe_edit
from services.stickers import SLOTS

router = new_router()

# ключ: (название, тип, описание)
F_INT, F_FLOAT, F_BOOL, F_STR = "int", "float", "bool", "str"

SECTIONS = {
    "economy": ("💰 Экономика", [
        ("start_bonus", "🎁 Стартовый бонус", F_INT),
        ("photo_price", "📸 Цена просмотра фото", F_INT),
        ("video_price", "🎬 Цена просмотра видео", F_INT),
        ("photo_reward", "✅ Награда за фото", F_INT),
        ("video_reward", "✅ Награда за видео", F_INT),
        ("referral_bonus", "👥 Базовая реф. награда", F_INT),
        ("admins_free", "👑 Админы смотрят бесплатно", F_BOOL),
        ("daily_bonus", "🎁 Ежедневный бонус /bonus (0 — выкл)", F_INT),
        ("partner_bonus", "🪞 Зеркало: NC владельцу за нового пользователя", F_INT),
        ("partner_create_bonus", "🪞 Зеркало: разовый бонус за создание", F_INT),
        ("partner_active_nc", "🪞 Зеркало: NC в сутки за активного пользователя", F_FLOAT),
        ("partner_daily_cap", "🪞 Зеркало: потолок NC за активность в сутки", F_INT),
        ("partner_pay_pct", "🪞 Зеркало: доля владельца от оплат, % (100 ⭐ → 5)", F_FLOAT),
    ]),
    "vip": ("💎 VIP и топы", [
        ("vip_price_stars", "⭐ Базовая цена VIP за 30 дн. (Stars)", F_INT),
        ("sale_pct", "🏷 Скидка на тарифы VIP, % (0 — нет)", F_INT),
        ("vip_days", "📅 Дней VIP за покупку", F_INT),
        ("vip_mult_content", "✨ Множитель награды за контент", F_FLOAT),
        ("vip_mult_referral", "👥 Множитель реф. награды", F_FLOAT),
        ("vip_mult_activity", "🎯 Множитель бонусов активности", F_FLOAT),
        ("vip_free_photos_day", "🎁 Бесплатных фото в день", F_INT),
        ("vip_free_videos_day", "🎁 Бесплатных видео в день", F_INT),
        ("top_vip_enabled", "🏆 VIP за топ авторов", F_BOOL),
        ("top_vip_period", "🗓 Период топа (week/month)", F_STR),
        ("top_vip_count", "🥇 Сколько мест награждать", F_INT),
        ("top_vip_days", "📅 Дней VIP победителям", F_INT),
        ("top_vip_viewers", "👀 VIP за топ зрителей", F_BOOL),
        ("top_vip_viewers_count", "👀 Сколько мест зрителей", F_INT),
        ("top_vip_viewers_days", "👀 Дней VIP зрителям", F_INT),
    ]),
    "xp": ("⭐ Опыт и активные друзья", [
        ("xp_view_photo", "📸 XP за просмотр фото", F_INT),
        ("xp_view_video", "🎬 XP за просмотр видео", F_INT),
        ("xp_upload_photo", "📤 XP за одобренное фото", F_INT),
        ("xp_upload_video", "📤 XP за одобренное видео", F_INT),
        ("xp_task", "📋 XP за задание", F_INT),
        ("xp_ref_active", "👥 XP за активного друга", F_INT),
        ("xp_per_star", "⭐ XP за 1 Star доната/покупки", F_INT),
        ("friend_active_views", "👥 Просмотров, чтобы друг стал активным", F_INT),
    ]),
    "referrals": ("👥 Рефералы", [
        ("referral_bonus", "🎁 Награда за регистрацию друга", F_INT),
        ("referred_bonus", "🎁 Бонус самому другу при входе", F_INT),
        ("ref_daily_limit", "🛡 Лимит приглашений за 24ч (0 — нет)", F_INT),
        ("ref_per_photos_n", "📸 Каждые N фото друга", F_INT),
        ("ref_per_photos_reward", "📸 …даёт NC", F_INT),
        ("ref_per_videos_n", "🎬 Каждые N видео друга", F_INT),
        ("ref_per_videos_reward", "🎬 …даёт NC", F_INT),
    ]),
    "features": ("🔌 Переключатели", [
        ("view_enabled", "👀 Просмотр", F_BOOL),
        ("upload_enabled", "📤 Загрузка", F_BOOL),
        ("purchases_enabled", "💰 Покупки", F_BOOL),
        ("tasks_enabled", "📋 Задания", F_BOOL),
        ("reports_enabled", "🚩 Жалобы", F_BOOL),
    ]),
    "streak": ("🔥 Серия дней", [
        ("streak_enabled", "🔥 Серия включена", F_BOOL),
        ("streak_start_days", "📅 С какого дня подряд платятся монеты", F_INT),
        ("streak_base", "🪙 NC в первый оплачиваемый день", F_INT),
        ("streak_step", "➕ Прибавка NC за каждый следующий день", F_INT),
        ("streak_cap", "🔝 Максимум NC за день серии", F_INT),
        ("streak_m7", "🏅 Бонус за 7 дней", F_INT),
        ("streak_m14", "🏅 Бонус за 14 дней", F_INT),
        ("streak_m30", "🏅 Бонус за 30 дней", F_INT),
        ("streak_m60", "🏅 Бонус за 60 дней", F_INT),
        ("streak_m100", "🏅 Бонус за 100 дней", F_INT),
        ("streak_notify", "💬 Писать человеку об итоге дня", F_BOOL),
        ("feat_badges", "🏅 Значки в профиле", F_BOOL),
    ]),
    "gifts": ("🎁 Подарки NC и рассылки", [
        ("feat_transfer", "🎁 Подарки NC друзьям включены", F_BOOL),
        ("gift_min", "🔻 Минимальная сумма подарка", F_INT),
        ("gift_fee_pct", "💸 Комиссия, % (сгорает)", F_INT),
        ("gift_daily_cap", "📅 Лимит подарков в сутки (NC)", F_INT),
        ("gift_min_days", "🗓 Возраст аккаунта отправителя, дней", F_INT),
        ("feat_notify", "🔔 Пользователь может отключить рассылки", F_BOOL),
        ("feat_favs", "⭐ Избранное", F_BOOL),
        ("reports_enabled", "🚩 Жалобы", F_BOOL),
    ]),
    "games": ("🎮 Игры", [
        ("feat_games", "🎮 Игры включены", F_BOOL),
        ("game_min_bet", "🔻 Минимальная ставка", F_INT),
        ("game_max_bet", "🔺 Максимальная ставка", F_INT),
        ("game_edge_pct", "🏦 Комиссия дома, % (RTP = 100 − это)", F_INT),
        ("game_daily_loss_cap", "🛡 Лимит проигрыша в сутки на игрока (0 = нет)", F_INT),
        ("game_max_payout", "🔝 Максимальная выплата за раунд", F_INT),
        ("game_cooldown", "⏱ Пауза между играми, сек", F_INT),
    ]),
    "interface": ("🎛 Интерфейс и система", [
        ("ui_modern", "🎨 Современный вид (цветные кнопки, карточка)", F_BOOL),
        ("brand_name", "🏷 Название бота (замена NEXORA в текстах)", F_STR),
        ("update_notice", "🔄 Уведомление об обновлении (auto/off)", F_STR),
        ("animated_emoji", "✨ Анимированные эмодзи", F_BOOL),
        ("notify_purchases", "🔔 Уведомлять владельцев о покупках", F_BOOL),
        ("feat_off_silent", "🔕 Выключенная функция молчит", F_BOOL),
        ("daily_summary", "📊 Ежедневная сводка владельцам", F_BOOL),
        ("daily_summary_hour", "🕒 Час сводки (UTC, 0-23)", F_INT),
        ("autoindex", "🔄 Автосинхронизация с группой при запуске", F_BOOL),
        ("backup_to_group", "💾 Копия базы в группу", F_BOOL),
        ("default_lang", "🌐 Язык по умолчанию (ru/en/…)", F_STR),
    ]),
    "payments": ("💳 Платежи", [
        ("donation_min", "❤️ Мин. донат (Stars)", F_INT),
        ("nc_vip_bonus_hours", "🎁 VIP-часы в подарок за покупку NC (скрыто от юзеров)", F_INT),
        ("nc_custom_enabled", "✏️ Своя сумма пополнения NC", F_BOOL),
        ("vip_lifetime_stars", "♾ VIP навсегда — цена в ⭐", F_INT),
        ("vip_lifetime_usd", "♾ VIP навсегда — цена в USDT", F_FLOAT),
        ("crypto_enabled", "💎 Крипта (USDT) в Pay: 1 — вкл, 0 — выкл", F_INT),
        ("crypto_usd_per_star", "💱 USD за 1 ⭐ (цена в крипте)", F_FLOAT),
        ("crypto_bonus_pct", "🎁 Бонус NC за крипту, %", F_INT),
        ("crypto_min_usd", "💎 Мин. сумма доната в USD", F_FLOAT),
        ("crypto_max_usd", "💎 Макс. сумма доната в USD", F_FLOAT),
        ("donation_max", "❤️ Макс. донат (Stars)", F_INT),
        ("donation_nc_per_star", "🪙 NC за 1⭐ доната (0 — нет)", F_INT),
    ]),
    "system": ("⚙️ Система", [
        ("mirror_bonus", "🪞 Бонус за зеркало", F_INT),
        ("autobackup_hours", "💾 Автобэкап каждые N ч (0 — выкл)", F_INT),
        ("autobackup_keep", "💾 Хранить копий", F_INT),
        ("broadcast_rate", "📨 Скорость рассылки (сообщ./сек)", F_INT),
    ]),
}
KEY_INFO = {k: (label, kind) for _, (_, items) in SECTIONS.items() for k, label, kind in items}


def fmt_value(key, kind):
    v = get_setting(key)
    if kind == F_BOOL:
        return "✅ вкл" if v else "⛔ выкл"
    return f"<b>{esc(v)}</b>"


async def render_section(section):
    title, items = SECTIONS[section]
    text = f"<b>{title}</b>\n\n" + "\n".join(
        f"{label}: {fmt_value(k, kind)}" for k, label, kind in items)
    text += "\n\nНажми параметр, чтобы изменить. Изменения применяются сразу."
    btns = [(("🔁 " if kind == F_BOOL else "✏️ ") + label[:28],
             f"god_{'tog' if kind == F_BOOL else 'set'}_{k}") for k, label, kind in items]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    if section == "economy":
        rows += [[("📦 Пакеты NC", "god_pkgs"), ("🎁 Донат-кнопки", "god_dn")],
                 [("📒 Журнал операций", "god_fin_all_0")]]
    if section == "vip":
        rows += [[("🏅 Последние награды топа", "god_awards")]]
    if section == "referrals":
        rows += [[("🎯 Пороги активности", "god_ms"), ("🏁 Цели по друзьям", "god_goals")]]
    if section == "gifts":
        rows += [[("📨 Рассылка", "god_bc"), ("🤖 Авторассылки", "god_ap")]]
    if section == "streak":
        rows += [[("🔥 Настройки серии в профиле", "god_cfg_interface")]]
    rows.append(back_row())
    return text, kb(rows)


@router.callback_query(F.data.regexp(r"^god_cfg_\w+$"))
async def cfg(callback: CallbackQuery, state: FSMContext):
    section = callback.data[8:]
    if section not in SECTIONS:
        await callback.answer()
        return
    await state.clear()
    await callback.answer()
    text, markup = await render_section(section)
    await safe_edit(callback.message, text, markup)


def _section_of(key):
    for name, (_, items) in SECTIONS.items():
        if any(k == key for k, _, _ in items):
            return name


@router.callback_query(F.data.startswith("god_tog_"))
async def toggle(callback: CallbackQuery):
    key = callback.data[8:]
    if key not in KEY_INFO or KEY_INFO[key][1] != F_BOOL:
        await callback.answer()
        return
    new = 0 if get_setting(key) else 1
    set_setting(key, new)
    audit(callback, "setting", key, f"{'on' if new else 'off'}")
    await callback.answer("Готово")
    text, markup = await render_section(_section_of(key))
    await safe_edit(callback.message, text, markup)


@router.callback_query(F.data.startswith("god_set_"))
async def set_start(callback: CallbackQuery, state: FSMContext):
    key = callback.data[8:]
    if key not in KEY_INFO:
        await callback.answer()
        return
    label, kind = KEY_INFO[key]
    await state.set_state(S.setting)
    await state.update_data(key=key)
    await callback.answer()
    hint = {"int": "целое число ≥ 0", "float": "число от 1 до 100, например 1.5",
            "str": "значение: week или month" if key == "top_vip_period" else "текст"}[kind]
    await callback.message.answer(
        f"✏️ <b>{label}</b>\nСейчас: {fmt_value(key, kind)}\n\nОтправь новое значение ({hint}).\n/cancel — отмена")


@router.message(S.setting, F.text)
async def set_finish(message: Message, state: FSMContext):
    key = (await state.get_data())["key"]
    label, kind = KEY_INFO[key]
    raw = message.text.strip().replace(",", ".")
    try:
        if kind == F_INT:
            val = int(raw)
            if val < 0 or val > 10**9:
                raise ValueError
        elif kind == F_FLOAT:
            val = float(raw)
            if not 1 <= val <= 100:
                raise ValueError
        else:
            val = raw
            if key == "top_vip_period" and val not in ("week", "month"):
                raise ValueError
    except ValueError:
        await message.answer("⚠️ Неверное значение. Попробуй ещё раз или /cancel.")
        return
    old = get_setting(key)
    set_setting(key, val)
    audit(message, "setting", key, f"{old} → {val}")
    await state.clear()
    text, markup = await render_section(_section_of(key))
    await message.answer("✅ Сохранено.\n\n" + text, reply_markup=markup)


# ---------- система ----------

@router.callback_query(F.data == "god_sys")
async def system(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    mod = int(get_setting("mod_chat_id") or 0)
    await safe_edit(
        callback.message,
        "⚙️ <b>Настройки</b>\n\n"
        f"📥 Группа модерации: <code>{mod or 'не задана (заявки идут админам в личку)'}</code>\n"
        f"🪙 Всего NC в экономике: <b>{get_total_coins()}</b>",
        kb([[("🔌 Переключатели функций", "god_cfg_features"), ("💳 Платежи", "god_cfg_payments")],
            [("⚙️ Система", "god_cfg_system"), ("🎛 Интерфейс", "god_cfg_interface")],
            [("🎨 Стикеры", "god_stickers"), ("✨ Эмодзи", "god_emoji")],
            [("📥 Группа модерации", "god_modchat"), ("💾 Бэкап сейчас", "god_backup")],
            back_row()]))


@router.callback_query(F.data == "god_backup")
async def backup(callback: CallbackQuery):
    await callback.answer("Делаю копию…")
    files = backup_all("manual")
    audit(callback, "backup", details=", ".join(f.name for f in files))
    for f in files:
        if Path(f).stat().st_size < 45 * 1024 * 1024:
            await callback.message.answer_document(FSInputFile(f), caption=f"💾 {Path(f).name}")
    await callback.message.answer(f"✅ Копии сохранены в папке backups/ ({len(files)} шт.).")


@router.callback_query(F.data == "god_modchat")
async def modchat(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.mod_chat)
    await callback.answer()
    await callback.message.answer(
        "📥 <b>Группа модерации</b>\n\n1. Создай группу и добавь туда бота (и зеркала) — "
        "сделай их администраторами.\n2. Отправь в группе команду <code>/setmod</code> "
        "— или пришли сюда ID группы (например <code>-1001234567890</code>).\n"
        "Отправь <code>0</code>, чтобы вернуться к отправке заявок админам в личку.")


@router.message(S.mod_chat, F.text)
async def modchat_set(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.lstrip("-").isdigit():
        await message.answer("⚠️ Нужно число. /cancel — отмена.")
        return
    from services import modgroups
    if int(raw) == 0:
        modgroups.detach_all()
    else:
        modgroups.attach(int(raw), make_main=True)
    audit(message, "setting", "mod_chat_id", raw)
    await state.clear()
    await message.answer(f"✅ Группа модерации: <code>{raw}</code>")


@router.message(F.text.startswith("/setmod"), F.chat.type.in_({"group", "supergroup"}))
async def setmod_in_group(message: Message, bot):
    from services import modgroups, memory
    archive = "архив" in (message.text or "").lower() or "archive" in (message.text or "").lower()
    kind = modgroups.attach(message.chat.id, make_main=not archive)
    audit(message, "group_attach", str(message.chat.id), kind or "extra")
    how = await memory.connect_group(bot, message.chat.id, message.from_user.id) if kind == "main" else "known"
    role = "основная" if kind == "main" else "дополнительная (архив)"
    await message.answer({
        "restored": "✅ Группа подключена. 🧠 Память найдена — библиотека подключена.",
        "known": "✅ Группа подключена. Библиотека уже подключена, память обновлена.",
        "scan": "✅ Группа подключена. Выполняется первичное сканирование материалов.",
        "busy": "✅ Группа выбрана. Подключение материалов уже идёт.",
    }[how] + f"\nРоль: <b>{role}</b>.\n/setmod_архив — подключить дополнительную группу.")

# ---------- стикеры ----------

@router.callback_query(F.data == "god_stickers")
async def stickers(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = [[(f"{'✅' if get_setting(key) else '▫️'} {label}", f"god_stk_{slot}")]
            for slot, (key, label) in SLOTS.items()]
    rows.append(back_row("god_sys"))
    await safe_edit(callback.message,
                    "🎨 <b>Стикеры</b>\n\nВыбери ситуацию и пришли стикер — бот будет отправлять его "
                    "пользователям. (Стикеры привязаны к боту: зеркала их не отправляют.)",
                    kb(rows))


@router.callback_query(F.data.startswith("god_stk_"))
async def sticker_pick(callback: CallbackQuery, state: FSMContext):
    slot = callback.data[8:]
    if slot not in SLOTS:
        await callback.answer()
        return
    await state.set_state(S.sticker)
    await state.update_data(slot=slot)
    await callback.answer()
    await callback.message.answer(f"Пришли стикер для: <b>{SLOTS[slot][1]}</b>.\n"
                                  "Отправь <code>-</code>, чтобы убрать. /cancel — отмена.")


@router.message(S.sticker, F.sticker | F.text)
async def sticker_set(message: Message, state: FSMContext):
    slot = (await state.get_data())["slot"]
    if message.sticker:
        set_setting(SLOTS[slot][0], message.sticker.file_id)
        txt = "✅ Стикер сохранён."
    elif (message.text or "").strip() == "-":
        set_setting(SLOTS[slot][0], "")
        txt = "✅ Стикер убран."
    else:
        await message.answer("Нужен стикер или «-».")
        return
    audit(message, "sticker", slot)
    await state.clear()
    await message.answer(txt)


# ---------- журнал ----------

@router.callback_query(F.data.regexp(r"^god_log_\d+$"))
async def log(callback: CallbackQuery):
    page = int(callback.data[8:])
    rows = get_admin_logs(PAGE + 1, page * PAGE)
    await callback.answer()
    lines = [f"<i>{r['created_at'][5:16]}</i> · <code>{r['admin_id']}</code>\n"
             f"{esc(r['action'])} {esc(r.get('target') or '')} "
             f"{esc((r['details'] or '')[:60])} → {esc(r.get('result') or '')}"
             for r in rows[:PAGE]]
    nav = pager("god_log_", page, len(rows) > PAGE)
    await safe_edit(callback.message, "🧾 <b>Журнал действий администраторов</b>\n\n"
                    + ("\n\n".join(lines) or "Пока пусто."),
                    kb(([nav] if nav else []) + [back_row()]))


@router.callback_query(F.data.regexp(r"^god_fin_\w+_\d+$"))
async def fin(callback: CallbackQuery):
    _, _, kind, page = callback.data.split("_")
    page = int(page)
    rows = finance_journal(None if kind == "all" else kind, PAGE + 1, page * PAGE)
    tot = ledger_totals()
    lines = [f"<code>#{r['id']}</code> {r['created_at'][5:16]} · "
             f"<code>{r['user_id']}</code> · <b>{r['amount']:+d}</b> → {r['balance_after']} · "
             f"{esc((r['kind'] or '?'))}: {esc((r['reason'] or '')[:40])}" for r in rows[:PAGE]]
    nav = pager(f"god_fin_{kind}_", page, len(rows) > PAGE)
    await callback.answer()
    await safe_edit(
        callback.message,
        f"📒 <b>Журнал финансовых операций</b>\nВыдано всего: {tot['issued']} NC · списано: {tot['spent']} NC\n\n"
        + ("\n".join(lines) or "Пусто."),
        kb([[("Все", "god_fin_all_0"), ("➕ Приход", "god_fin_in_0"), ("➖ Расход", "god_fin_out_0")]]
           + ([nav] if nav else []) + [back_row("god_cfg_economy")]))
