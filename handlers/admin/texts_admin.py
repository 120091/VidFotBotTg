"""GOD PANEL → Тексты бота: любая строка интерфейса на любом из 7 языков.

Поток: язык → список строк (✏️ = уже правили) → строка → «Изменить» → текст →
предпросмотр (как увидит пользователь) → «Сохранить» или отмена. «Вернуть стандартный» — откат.
"""
import html
import re

from aiogram import F
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import SUPPORTED_LANGS
from handlers.admin.base import S, audit, new_router, pager
from handlers.common import kb, safe_edit
from services import i18n, texts

router = new_router()
ROWS_PER_PAGE = 10
_LANG_NAMES = i18n.LANG_NAMES
_CARD = re.compile(r"^god_txk_([a-z]{2})_(.+)$")


def _keys():
    return list(i18n.STRINGS["ru"].keys())


def _short(text, n=22):
    plain = re.sub(r"<[^>]+>", "", text or "").replace("\n", " ").strip()
    return plain if len(plain) <= n else plain[:n - 1] + "…"


def _card_text(lang, key):
    cur = texts.current(lang, key)
    ph = sorted(texts.placeholders(i18n.base_text(lang, key)))
    state = "✏️ изменён в админке" if texts.is_overridden(lang, key) else "стандартный"
    return (f"✏️ <b>{html.escape(key)}</b> · {_LANG_NAMES.get(lang, lang)}\n"
            f"Статус: <i>{state}</i>\n"
            f"Плейсхолдеры (их нужно сохранить): {', '.join('{' + p + '}' for p in ph) or 'нет'}\n\n"
            f"<b>Сейчас пользователь видит:</b>\n<pre>{html.escape(cur)}</pre>")


@router.callback_query(F.data == "god_tx")
async def tx_home(callback: CallbackQuery):
    await callback.answer()
    rows = []
    for code in SUPPORTED_LANGS:
        rows.append((_LANG_NAMES.get(code, code), f"god_txl_{code}_0"))
    grid = [rows[i:i + 2] for i in range(0, len(rows), 2)]
    await safe_edit(callback.message,
                    "✏️ <b>Тексты бота</b>\n\nЗдесь можно поменять любую строку интерфейса.\n"
                    f"Всего строк: <b>{len(_keys())}</b> на каждом языке. ✏️ — уже изменённые.\n\n"
                    "Выбери язык:",
                    kb(grid + [[("🏠 Панель", "god_home")]]))


@router.callback_query(F.data.regexp(r"^god_txl_[a-z]{2}_\d+$"))
async def tx_list(callback: CallbackQuery):
    await callback.answer()
    _, _, lang, page = callback.data.split("_")
    page = int(page)
    keys = _keys()
    pages = max(1, (len(keys) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE)
    page = max(0, min(page, pages - 1))
    chunk = keys[page * ROWS_PER_PAGE:(page + 1) * ROWS_PER_PAGE]
    rows = []
    for key in chunk:
        mark = "✏️ " if texts.is_overridden(lang, key) else ""
        label = f"{mark}{key}: {_short(texts.current(lang, key))}"
        rows.append([(label[:60], f"god_txk_{lang}_{key}")])
    rows.append(pager(f"god_txl_{lang}_", page, page < pages - 1))
    rows.append([("⬅️ Языки", "god_tx"), ("🏠 Панель", "god_home")])
    await safe_edit(callback.message,
                    f"✏️ <b>{_LANG_NAMES.get(lang, lang)}</b> · страница {page + 1}/{pages}\n"
                    "Нажми строку, чтобы посмотреть и изменить.",
                    kb(rows))


@router.callback_query(F.data.regexp(r"^god_txk_[a-z]{2}_.+$"))
async def tx_card(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    m = _CARD.match(callback.data)
    if not m:
        return
    lang, key = m.group(1), m.group(2)
    if key not in i18n.STRINGS["ru"]:
        await callback.message.answer("Такой строки нет.")
        return
    rows = [[("✏️ Изменить", f"god_txe_{lang}_{key}")]]
    if texts.is_overridden(lang, key):
        rows.append([("♻️ Вернуть стандартный", f"god_txr_{lang}_{key}")])
    rows.append([("⬅️ К списку", f"god_txl_{lang}_0"), ("🏠 Панель", "god_home")])
    await safe_edit(callback.message, _card_text(lang, key), kb(rows))


@router.callback_query(F.data.regexp(r"^god_txe_[a-z]{2}_.+$"))
async def tx_edit(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    _, _, lang, key = callback.data.split("_", 3)
    if key not in i18n.STRINGS["ru"]:
        return
    await state.set_state(S.tx_edit)
    await state.update_data(lang=lang, key=key, pending=None)
    base = i18n.base_text(lang, key) or ""
    ph = sorted(texts.placeholders(base))
    await callback.message.answer(
        f"✏️ Новый текст для <b>{html.escape(key)}</b> ({_LANG_NAMES.get(lang, lang)}).\n\n"
        "Отправь текст одним сообщением. Можно форматировать: жирный, курсив, подчёркивание, "
        "зачёркивание, спойлер, эмодзи.\n"
        f"Обязательные плейсхолдеры: {', '.join('{' + p + '}' for p in ph) or 'нет'}\n\n"
        "Для отмены — /cancel.")


@router.message(S.tx_edit, F.text)
async def tx_new_text(message: Message, state: FSMContext):
    if message.text.strip().startswith("/cancel"):
        await state.clear()
        await message.answer("Отменено.")
        return
    data = await state.get_data()
    lang, key = data.get("lang"), data.get("key")
    if not lang or not key:
        await state.clear()
        await message.answer("Сессия редактирования сброшена. Открой раздел заново.")
        return
    new = message.html_text          # html_text сохраняет форматирование, которое админ ввёл кнопками
    ok, err = texts.check(lang, key, new)
    if not ok:
        await message.answer(err)
        return
    try:                              # предпросмотр тем же способом, каким бот шлёт текст пользователям
        await message.answer(new, parse_mode=ParseMode.HTML)
    except TelegramBadRequest as error:
        await message.answer(f"⚠️ В тексте ошибка разметки: {html.escape(str(error))}\n"
                             "Исправь (проверь, что теги закрыты) и отправь снова.")
        return
    await state.update_data(pending=new)
    await message.answer(
        "⬆️ Так текст выглядит у пользователя. Сохранить?",
        reply_markup=kb([[("✅ Сохранить", "god_txs")], [("✖️ Отмена", f"god_txk_{lang}_{key}")]]))


@router.callback_query(F.data == "god_txs")
async def tx_save(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang, key, pending = data.get("lang"), data.get("key"), data.get("pending")
    if not (lang and key and pending):
        await callback.answer("Нечего сохранять. Отправь текст заново.", show_alert=True)
        return
    texts.set_text(lang, key, pending)
    audit(callback, "text_edit", target=f"{lang}:{key}", details=f"{len(pending)} симв.")
    await state.clear()
    await callback.answer("Сохранено")
    await callback.message.answer(
        f"✅ Текст <b>{html.escape(key)}</b> ({_LANG_NAMES.get(lang, lang)}) сохранён. "
        "Пользователи увидят его сразу.",
        reply_markup=kb([[("🔎 Открыть строку", f"god_txk_{lang}_{key}")], [("🏠 Панель", "god_home")]]))


@router.callback_query(F.data.regexp(r"^god_txr_[a-z]{2}_.+$"))
async def tx_reset(callback: CallbackQuery):
    _, _, lang, key = callback.data.split("_", 3)
    if key not in i18n.STRINGS["ru"]:
        await callback.answer()
        return
    removed = texts.reset(lang, key)
    audit(callback, "text_reset", target=f"{lang}:{key}", details="возврат к стандартному" if removed else "нет правки")
    await callback.answer("Возвращён стандартный текст")
    await safe_edit(callback.message, _card_text(lang, key),
                    kb([[("✏️ Изменить", f"god_txe_{lang}_{key}")],
                        [("⬅️ К списку", f"god_txl_{lang}_0"), ("🏠 Панель", "god_home")]]))
