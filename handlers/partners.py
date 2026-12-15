"""«Мои боты»: список ботов пользователя, статистика, создание, рассылка, чёрный список."""
import asyncio
import html
import re
from urllib.parse import quote

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ManagedBotUpdated, Message

from database import partners
from database.db import get_setting
from handlers.common import esc, kb
from services import botpool

router = Router()
TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
MAX_BOTS = 1          # обычный пользователь — одно зеркало
MAX_BOTS_STAFF = 999  # владельцу и админам — без ограничений


def _limit(user_id):
    from handlers.common import is_admin
    return MAX_BOTS_STAFF if is_admin(user_id) else MAX_BOTS


class PB(StatesGroup):
    token = State()
    mailing = State()
    ban = State()


async def mirror_created_notice(bot_id, owner_id, username):
    """Владелец проекта получает заявку с данными владельца нового зеркала."""
    from config import OWNER_IDS
    from database.db import get_user
    user = get_user(owner_id) or {}
    first = html.escape(str(user.get("first_name") or "—"))
    nick = f"@{html.escape(str(user['username']))}" if user.get("username") else "без username"
    text = ("🪞 <b>Создано новое зеркало — ожидает доступ к архиву</b>\n\n"
            f"Бот: @{html.escape(str(username or 'unknown'))}\n"
            f"ID бота: <code>{int(bot_id)}</code>\n"
            f"Создатель: {first} · {nick}\n"
            f"ID создателя: <code>{int(owner_id)}</code>\n\n"
            "Добавь зеркало в группу модерации/архива и выдай ему доступ. "
            "До одобрения пользователям показывается сообщение об ожидании контента.")
    for admin_id in sorted(OWNER_IDS):
        await botpool.notify_user(admin_id, text)


def _title(b):
    return "@" + (b["username"] or str(b["bot_id"]))


INTRO = (
    "💡 <b>Своё зеркало NEXORA</b>\n\n"
    "Создай собственного бота — он станет точной копией основного: тот же контент, те же функции.\n\n"
    "1️⃣ <b>Безопасность при блокировке</b>\nЕсли основной бот заблокируют, твой продолжит работать.\n\n"
    "2️⃣ <b>Монеты за пользователей</b>\nКаждый новый пользователь, запустивший твоего бота, приносит тебе "
    "<b>+{bonus} NC</b> и становится твоим рефералом.\n\n"
    "3️⃣ <b>Монеты за оплаты</b>\nКогда люди в твоём боте покупают или донатят через Nexora Pay, "
    "ты получаешь <b>{per}%</b> от их звёзд в монетах (с каждых 100 ⭐ — {per_100} NC).\n\n"
    "4️⃣ <b>Бонус за создание</b>\nРазово <b>+{create} NC</b> за первое зеркало.\n\n"
    "5️⃣ <b>Доход за активность</b>\nКаждый день: <b>{act} NC</b> за каждого активного пользователя бота "
    "(до {cap} NC в сутки).\n\n"
    "6️⃣ <b>Уровни</b>\n🥈 30 чел. ×1.25 · 🥇 150 чел. ×1.5 · 💎 500 чел. ×2 — множитель на доход с оплат и активности.\n\n"
    "<blockquote><i>Один пользователь — одно зеркало.</i></blockquote>")


AFFILIATE = (
    "\n\n━━━━━━━━━━━━━━\n"
    "💸 <b>Второй доход: партнёрская программа Telegram</b>\n\n"
    "У Telegram есть официальная <b>Партнёрская программа</b> для ботов. Ты открываешь её для "
    "своего бота и сам решаешь, <b>какой процент</b> от покупок звёзд отдаёшь тому, кто привёл "
    "покупателя, и на какой срок. Дальше любой человек или канал берёт в «Настройки → Мои звёзды» "
    "свою ссылку и приводит тебе людей — а Telegram сам считает и переводит ему долю. "
    "Никаких ручных выплат и договорённостей.\n\n"
    "Что это даёт тебе:\n"
    "• <b>бесплатный трафик</b> — чужие каналы и люди рекламируют твоего бота за свой процент;\n"
    "• платишь <b>только с реальных покупок</b>: нет продажи — нет расхода;\n"
    "• процент и срок задаёшь сам (от 0,1% до 80%; срок можно не ставить — тогда бессрочно);\n"
    "• это <b>дополнительно</b> к доходу внутри NEXORA — одно другому не мешает.\n\n"
    "Как включить (2 минуты, всё на твоей стороне):\n"
    "1️⃣ <b>@BotFather</b> → <code>/mybots</code> → свой бот;\n"
    "2️⃣ <b>Edit Bot / Редактировать</b> → <b>Affiliate program / Партнёрская программа</b>;\n"
    "3️⃣ выставь процент, при желании — срок, и сохрани;\n"
    "4️⃣ готово: твой бот появился в списке программ, партнёры сами начнут брать ссылки.\n\n"
    "Что важно помнить:\n"
    "• рефералом считается только <b>новый</b> пользователь, впервые открывший бота по ссылке;\n"
    "• процент и срок после запуска можно только <b>повышать</b>; снизить — лишь закрыв программу "
    "и создав новую;\n"
    "• заработанное партнёрам остаётся, а по уже приведённым людям они получают долю до конца срока;\n"
    "• звёзды с партнёрки доступны к выводу через Fragment через 21 день.\n\n"
    "<blockquote><i>Мы ничего не настраиваем за тебя: проценты и сроки — только твоё решение "
    "в BotFather, они нигде в боте не меняются.</i></blockquote>")


def _rand_username():
    """Полностью случайный username: буквы любого регистра, цифры, возможно один «_»;
    заканчивается на bot в случайной записи (_bot, bot, Bot, _Bot, BOT, _BOT)."""
    import random
    import string
    al = string.ascii_letters + string.digits
    body = random.choice(string.ascii_letters) + "".join(random.choices(al, k=random.randint(3, 18)))
    if random.random() < 0.35 and len(body) > 4:
        i = random.randint(2, len(body) - 2)
        body = body[:i] + "_" + body[i:]
    return body + random.choice(["_bot", "bot", "Bot", "_Bot", "BOT", "_BOT"])


def _rand_name():
    """Имя бота: всегда «Nexora», затем пробел или тире и случайное слово из букв и цифр."""
    import random
    import string
    word = "".join(random.choices(string.ascii_letters + string.digits, k=random.randint(3, 10)))
    return "Nexora" + random.choice([" ", "-"]) + word


async def _home(target, uid, bot=None):
    bots = partners.list_bots(uid)
    pct = float(get_setting("partner_pay_pct") or 0)
    text = INTRO.format(bonus=int(get_setting("partner_bonus")), per=f"{pct:g}", per_100=f"{100 * pct / 100:g}",
                       create=int(float(get_setting("partner_create_bonus") or 0)),
                       act=f"{float(get_setting('partner_active_nc') or 0):g}",
                       cap=int(float(get_setting("partner_daily_cap") or 0)))
    if bots:
        text += f"\n\n{partners.tier(bots[0]['bot_id'])[0]} · пользователей: {partners.stats(bots[0]['bot_id'])['users']}"
    text += AFFILIATE
    rows = [[(f"🤖 Мой бот: {_title(bots[0])}", f"pb_v_{bots[0]['bot_id']}")]] if bots else []
    if not bots:
        me = await (botpool.primary() or bot or target.bot).me()
        link = (f"https://t.me/newbot/{me.username}/{_rand_username()}"
                f"?name={quote(_rand_name())}")
        rows += [[("➕ Создать бота", link)],
                 [("❓ Создать вручную через BotFather", "pb_token")]]
    rows += [[("« Назад", "pb_close"), ("Обновить", "p_bots")]]
    await target.answer(text, reply_markup=kb(rows))


@router.callback_query(F.data == "p_bots")
async def open_bots(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await _home(callback.message, callback.from_user.id, callback.bot)


@router.message(Command("mybots"))
async def mybots_cmd(message: Message, state: FSMContext):
    await state.clear()
    from services.features import is_on
    if is_on("partners"):
        await _home(message, message.from_user.id, message.bot)


@router.callback_query(F.data == "pb_close")
async def close(callback: CallbackQuery):
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass


def _own(callback, bot_id):
    b = partners.get_bot(bot_id)
    return b if b and b["owner_id"] == callback.from_user.id and b["status"] != "deleted" else None


@router.callback_query(F.data.regexp(r"^pb_v_\d+$"))
async def view(callback: CallbackQuery):
    b = _own(callback, callback.data.rsplit("_", 1)[1])
    await callback.answer()
    if not b:
        return
    st = partners.stats(b["bot_id"])
    rows = [[("🔗 Открыть бота", f"https://t.me/{b['username']}")],
            [("⏸ Пауза" if b["status"] == "active" else "▶️ Включить", f"pb_t_{b['bot_id']}"),
             ("📣 Рассылка", f"pb_m_{b['bot_id']}")],
            [("🚫 Чёрный список", f"pb_b_{b['bot_id']}"), ("🗑 Удалить", f"pb_d_{b['bot_id']}")],
            [("⬅️ К списку", "p_bots")]]
    await callback.message.answer(
        f"🪞 <b>Твоё зеркало {_title(b)}</b> · {'🟢 работает' if b['status'] == 'active' else '⏸ пауза' if b['status'] == 'paused' else '⏳ подключается' if b['status'] == 'pending' else '⚠️ ошибка'}\n"
        f"{esc(b.get('last_error') or '')}\n"
        f"👥 Пользователей: <b>{st['users']}</b>\n👀 Просмотров: <b>{st['views']}</b>\n"
        f"💰 Заработано: <b>{st['earned']} NC</b>\n🚫 В чёрном списке: {st['banned']}", reply_markup=kb(rows))


@router.callback_query(F.data.regexp(r"^pb_[tdy]_\d+$"))
async def act(callback: CallbackQuery):
    kind, bid = callback.data.split("_")[1], callback.data.rsplit("_", 1)[1]
    b = _own(callback, bid)
    if not b:
        await callback.answer("⛔", show_alert=True)
        return
    if kind == "t":
        if b["status"] == "pending":
            await callback.answer("Зеркало ещё ждёт подключения к группе.", show_alert=True)
            return
        partners.set_status(b["bot_id"], "paused" if b["status"] == "active" else "active")
        await callback.answer("Готово")
    elif kind == "d":
        await callback.answer()
        await callback.message.answer(f"Удалить {_title(b)} из списка? Бот перестанет работать здесь "
                                      "(сам бот в @BotFather останется у тебя).",
                                      reply_markup=kb([[("🗑 Да", f"pb_y_{bid}"), ("✖️ Нет", "p_bots")]]))
    else:
        partners.wipe(b["bot_id"])
        await callback.answer("Удалено")
        await _home(callback.message, callback.from_user.id)


# ---------- создание ----------
@router.managed_bot()
async def managed(update: ManagedBotUpdated, bot):
    owner, new = update.user.id, update.bot_user
    try:
        token = await bot.get_managed_bot_token(user_id=new.id)
    except Exception as e:
        await botpool.notify_user(owner, f"⚠️ Не удалось получить доступ к новому боту: {html.escape(str(e))}")
        return
    if len(partners.list_bots(owner)) >= _limit(owner) \
            or not partners.add_bot(new.id, owner, new.username, token):
        return
    await mirror_created_notice(new.id, owner, new.username)
    from services import mirrors
    ok, why = await mirrors.connect(new.id)
    if ok:
        await botpool.notify_user(
            owner,
            f"✅ <b>Зеркало @{new.username} работает</b>\n\n"
            f"Открой его и нажми Start: https://t.me/{new.username}\n"
            "Это твой собственный бот с тем же контентом и теми же монетами, что и в основном — "
            "баланс, VIP и всё остальное общее. Обновления NEXORA приходят в зеркало автоматически.")
    else:
        await botpool.notify_user(owner, f"⚠️ Зеркало @{new.username} создано, но запуск не удался: {html.escape(why)}.")
        await group_hint(new.id, new.username)


@router.callback_query(F.data == "pb_token")
async def ask_token(callback: CallbackQuery, state: FSMContext):
    await state.set_state(PB.token)
    await callback.answer()
    await callback.message.answer(
        "❓ <b>Создание вручную</b>\n\n1. Открой @BotFather → /newbot, придумай имя и username.\n"
        "2. Скопируй токен и отправь его сюда одним сообщением. Я сразу удалю твоё сообщение с токеном "
        "и сохраню токен только в базе (никому не показываю).",
        reply_markup=kb([[("« Назад", "p_bots")]]))


@router.message(PB.token, F.text)
async def got_token(message: Message, state: FSMContext, bot):
    raw = message.text.strip()
    try:
        await message.delete()
    except Exception:
        pass
    if not TOKEN_RE.match(raw):
        await message.answer("⚠️ Это не похоже на токен. Попробуй ещё раз или /cancel.")
        return
    from aiogram import Bot
    test = Bot(raw)
    try:
        me = await test.get_me()
    except Exception:
        await message.answer("⚠️ Telegram не принял этот токен.")
        return
    finally:
        await test.session.close()
    if len(partners.list_bots(message.from_user.id)) >= _limit(message.from_user.id):
        await message.answer("Достигнут лимит ботов. Владельцам и админам лимит не мешает.")
        return
    if me.id in botpool.POOL:
        await message.answer("Этот бот уже используется как основной/зеркало.")
        return
    if not partners.add_bot(me.id, message.from_user.id, me.username, raw):
        await message.answer("⚠️ Этот бот принадлежит другому пользователю.")
        return
    await state.clear()
    await mirror_created_notice(me.id, message.from_user.id, me.username)
    from services import mirrors
    ok, why = await mirrors.connect(me.id)
    if ok:
        await message.answer(f"✅ <b>Зеркало @{me.username} работает.</b>\n"
                             f"Открой и нажми Start: https://t.me/{me.username}")
    else:
        await message.answer(f"⚠️ Токен принят, но запуск не удался: {html.escape(why)}.")
        await group_hint(me.id, me.username)
    await _home(message, message.from_user.id, bot)


async def group_hint(bot_id, username):
    """Зеркало не поднялось само: владельцу NEXORA уходит отчёт и кнопка «поднять ещё раз»."""
    from config import OWNER_IDS
    for owner in sorted(OWNER_IDS):
        await botpool.notify_user(
            owner, f"🪞 Зеркало @{username} не запустилось\n🆔 ID: <code>{bot_id}</code>\n\n"
                   "Нажми «Поднять» — бот сам поставит вебхук и включит зеркало. "
                   "Если не помогает, владельцу зеркала нужно создать его заново.",
            reply_markup=kb([[("🔁 Поднять", f"pb_act_{bot_id}")]]))


@router.callback_query(F.data.regexp(r"^pb_act_\d+$"))
async def manual_activate(callback: CallbackQuery):
    from config import OWNER_IDS
    if callback.from_user.id not in OWNER_IDS:
        await callback.answer("⛔", show_alert=True)
        return
    bid = int(callback.data.rsplit("_", 1)[1])
    row = partners.get_bot(bid)
    if not row or row["status"] != "pending":
        await callback.answer("Это зеркало уже подключено или удалено.", show_alert=True)
        return
    await callback.answer("Поднимаю…")
    from services import mirrors
    ok, why = await mirrors.connect(bid, force=True)
    await callback.message.answer("✅ Зеркало работает." if ok else f"⚠️ Не вышло: {html.escape(why)}")


# ---------- рассылка ----------
@router.callback_query(F.data.regexp(r"^pb_m_\d+$"))
async def mail_start(callback: CallbackQuery, state: FSMContext):
    b = _own(callback, callback.data.rsplit("_", 1)[1])
    if not b:
        await callback.answer("⛔", show_alert=True)
        return
    from database.db import parse_dt, utcnow
    last = parse_dt(b.get("last_mailing"))
    if last and (utcnow() - last).total_seconds() < 3600:
        await callback.answer("Рассылку можно делать раз в час.", show_alert=True)
        return
    await state.set_state(PB.mailing)
    await state.update_data(bid=b["bot_id"])
    await callback.answer()
    await callback.message.answer(f"📣 Текст рассылки для {len(partners.audience(b['bot_id']))} пользователей "
                                  "твоего бота (до 1000 символов, без ссылок на чужие ресурсы). /cancel — отмена")


@router.message(PB.mailing, F.text)
async def mail_send(message: Message, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    b = partners.get_bot(d["bid"])
    if not b or b["owner_id"] != message.from_user.id or message.text.startswith("/"):
        return
    text = html.escape(message.text.strip()[:1000])
    bot = botpool.POOL.get(b["bot_id"])
    if not bot:
        await message.answer("Бот сейчас не запущен.")
        return
    from database.db import add_admin_log, now_str, conn_ctx
    with conn_ctx() as c:
        c.execute("UPDATE partner_bots SET last_mailing = ? WHERE bot_id = ?", (now_str(), b["bot_id"]))
    add_admin_log(message.from_user.id, "partner_mailing", target=str(b["bot_id"]), details=text[:200])
    await message.answer("📣 Рассылка запущена.")

    async def job():
        ok = 0
        for uid in partners.audience(b["bot_id"]):
            try:
                await bot.send_message(uid, text)
                ok += 1
            except Exception:
                pass
            await asyncio.sleep(0.05)
        await botpool.notify_user(message.from_user.id, f"✅ Рассылка завершена: доставлено {ok}.")
    asyncio.create_task(job())


# ---------- чёрный список ----------
@router.callback_query(F.data.regexp(r"^pb_b_\d+$"))
async def ban_menu(callback: CallbackQuery, state: FSMContext):
    b = _own(callback, callback.data.rsplit("_", 1)[1])
    if not b:
        await callback.answer("⛔", show_alert=True)
        return
    await state.set_state(PB.ban)
    await state.update_data(bid=b["bot_id"])
    await callback.answer()
    cur = ", ".join(f"<code>{u}</code>" for u in partners.blacklist_list(b["bot_id"])) or "пусто"
    await callback.message.answer(f"🚫 Чёрный список: {cur}\n\nОтправь ID, чтобы добавить, или <code>-ID</code>, "
                                  "чтобы убрать. /cancel — выход")


@router.message(PB.ban, F.text)
async def ban_set(message: Message, state: FSMContext):
    d = await state.get_data()
    raw = message.text.strip()
    if raw.startswith("/"):
        await state.clear()
        return
    try:
        uid = int(raw.lstrip("-"))
    except ValueError:
        await message.answer("⚠️ Нужен числовой ID.")
        return
    partners.blacklist(d["bid"], abs(uid), on=not raw.startswith("-"))
    await message.answer("✅ Готово. Ещё ID или /cancel.")
