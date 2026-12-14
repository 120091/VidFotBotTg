"""ИИ-бот: чат, голос, фото, видео/кружки, документы, картинки, файлы, тарифы за Stars.
Запуск: python bot.py (из папки ai_bot). Ключи и токен — в .env (см. .env.example)."""
import asyncio
import io
import os
import tempfile
import traceback

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, LabeledPrice, Message, PreCheckoutQuery, ReplyKeyboardMarkup)

import config
import db
import filegen
import md
import plans
import providers
import routing
from i18n import REPLY_LANGS, UI_LANGS, all_variants, guess, tr
from keypool import POOLS

BRAND = os.getenv("AI_BRAND", "Nexora AI")
from aiogram import Router  # noqa: E402

router = Router()
router.message.filter(F.chat.type == "private")
LOCKS = {}
PENDING = {}                      # uid → 'img' | 'file' (ждём описание)
GLOBAL = asyncio.Semaphore(config.GLOBAL_CONCURRENCY)
TEXT_EXT = {"txt", "md", "csv", "json", "py", "js", "ts", "html", "css", "xml", "yaml", "yml", "log", "sql", "java", "c", "cpp", "go", "rs", "php", "sh", "ini"}
GREEN, BLUE = "success", "primary"


# ---------- вспомогательное ----------

def get_user(message):
    f = message.from_user
    return db.user(f.id, {"lang": guess(f.language_code), "username": f.username, "name": f.first_name})


def L(u):
    return u.get("lang") or "en"


def ikb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d, **({"style": s} if s else {}))
                                                   for t, d, s in row] for row in rows])


def main_kb(lang):
    k = lambda key: KeyboardButton(text=tr(lang, key))
    return ReplyKeyboardMarkup(keyboard=[[k("b_chat"), k("b_new")], [k("b_img"), k("b_file")], [k("b_model"), k("b_mode")],
                                         [k("b_plan"), k("b_me")], [k("b_lang")]],
                               resize_keyboard=True, is_persistent=True, input_field_placeholder=BRAND + " ✦")


def tier_name(u):
    return tr(L(u), "tier_" + db.active_tier(u))


async def send_long(message, text, status=None):
    parts = md.fix_fences(md.split(text))
    for i, p in enumerate(parts):
        html_text = md.to_html(p)
        try:
            if i == 0 and status:
                await status.edit_text(html_text, parse_mode=ParseMode.HTML)
            else:
                await message.answer(html_text, parse_mode=ParseMode.HTML)
        except TelegramBadRequest:
            if i == 0 and status:
                await status.edit_text(p[:4000], parse_mode=None)
            else:
                await message.answer(p[:4000], parse_mode=None)


async def download(bot, file_id, size):
    if size and size > config.MAX_DOWNLOAD:
        return None
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    return buf.getvalue()


def no_keys():
    return not any(p.keys for p in POOLS.values())


async def guard(message, u, kind):
    """Бан, лимиты, «одно сообщение за раз». Возвращает (ok, how) — how нужен для возврата лимита."""
    lang = L(u)
    if u.get("banned"):
        await message.answer(tr(lang, "banned"))
        return False, None
    if no_keys():
        await message.answer(tr(lang, "no_keys"))
        return False, None
    ok, _ = plans.check(u, kind)
    if not ok:
        await message.answer(tr(lang, "limit", kind=tr(lang, "kind_" + kind)), reply_markup=plans_kb(lang))
        return False, None
    return True, None


def plans_kb(lang):
    return ikb([[("💎 Plus", "plan:plus", BLUE), ("👑 Pro", "plan:pro", GREEN)]])


async def run_task(message, u, kind, work, status_key="thinking"):
    """Общая обёртка: блокировка пользователя, лимит, статус-сообщение, возврат лимита при ошибке."""
    uid, lang = u["user_id"], L(u)
    ok, _ = await guard(message, u, kind)
    if not ok:
        return
    lock = LOCKS.setdefault(uid, asyncio.Lock())
    if lock.locked():
        await message.answer(tr(lang, "busy"))
        return
    async with lock, GLOBAL:
        how = plans.consume(u, kind)
        status = await message.answer(tr(lang, status_key))
        try:
            await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
            await work(status)
        except providers.ProviderError as e:
            plans.refund(u, how, kind)
            await _fail(status, lang, e)
        except Exception as e:
            plans.refund(u, how, kind)
            traceback.print_exc()
            await _fail(status, lang, e)


async def _fail(status, lang, e):
    msg = str(e)
    for p in POOLS.values():
        for k in p.keys:
            msg = msg.replace(k, "***")
    try:
        await status.edit_text(tr(lang, "err", e=msg[:200]), parse_mode=None)
    except Exception:
        pass


# ---------- чат ----------

async def chat_reply(message, u, status, text, media=None, remember=None):
    model_key = u.get("model") or "auto"
    if not plans.model_allowed(u, model_key):
        model_key = "auto"
    steps = routing.VISION if media else routing.MODELS[model_key][1]
    hist = db.history(u["user_id"])[-config.HISTORY_TURNS * 2:]
    msgs = hist + [("user", text)]
    system = routing.system_prompt(u.get("mode") or "assistant", u.get("reply_lang"), L(u), BRAND)
    answer, used = await providers.run_chain(steps, msgs, system=system, media=media)
    db.push_history(u["user_id"], "user", remember or text, config.HISTORY_TURNS)
    db.push_history(u["user_id"], "assistant", answer, config.HISTORY_TURNS)
    await send_long(message, answer, status)


@router.message(CommandStart())
async def start(message: Message, command: CommandObject):
    f = message.from_user
    existed = db.user(f.id)
    u = get_user(message)
    arg = (command.args or "").strip()
    if not existed and arg.startswith("ref_") and arg[4:].isdigit() and int(arg[4:]) != f.id and db.user(int(arg[4:])):
        db.update(f.id, ref_by=int(arg[4:]), bonus=plans.REF_BONUS)
        with db.conn() as c:
            c.execute("UPDATE users SET bonus=bonus+? WHERE user_id=?", (plans.REF_BONUS, int(arg[4:])))
    u = db.user(f.id)
    lang = L(u)
    left = plans.limit_for(u, "text") - db.used(f.id, "text")
    await message.answer("⚡", reply_markup=main_kb(lang))
    await message.answer(tr(lang, "hello", brand=BRAND, tier=tier_name(u), text=max(0, left)),
                         reply_markup=ikb([[("🤖 " + tr(lang, "b_model")[2:].strip(), "open:model", BLUE),
                                            ("💎 " + tr(lang, "b_plan")[2:].strip(), "open:plan", GREEN)],
                                           [("🌐 " + tr(lang, "b_lang")[2:].strip(), "open:lang", None)]]))


@router.message(Command("new"))
async def new_chat(message: Message):
    u = get_user(message)
    db.clear_history(u["user_id"])
    await message.answer(tr(L(u), "new_done"))


@router.message(Command("model"))
async def model_cmd(message: Message):
    await show_models(message, get_user(message))


def models_kb(u):
    cur = u.get("model") or "auto"
    rows, row = [], []
    for key, (title, _) in routing.MODELS.items():
        row.append((("✅ " if key == cur else "") + title + ("" if plans.model_allowed(u, key) else " 🔒"),
                    f"model:{key}", GREEN if key == cur else None))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return ikb(rows)


async def show_models(message, u):
    cur = u.get("model") or "auto"
    await message.answer(tr(L(u), "model_pick", cur=routing.MODELS.get(cur, routing.MODELS["auto"])[0]), reply_markup=models_kb(u))


@router.callback_query(F.data.startswith("model:"))
async def model_set(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    key = cb.data.split(":", 1)[1]
    if not u or key not in routing.MODELS:
        return await cb.answer()
    if not plans.model_allowed(u, key):
        need = "plus" if key in plans.MODELS_BY_TIER["plus"] else "pro"
        return await cb.answer(tr(L(u), "locked", tier=need.capitalize()), show_alert=True)
    db.update(u["user_id"], model=key)
    u["model"] = key
    await cb.answer(tr(L(u), "set"))
    try:
        await cb.message.edit_text(tr(L(u), "model_pick", cur=routing.MODELS[key][0]), reply_markup=models_kb(u))
    except TelegramBadRequest:
        pass


@router.message(Command("mode"))
async def mode_cmd(message: Message):
    await show_modes(message, get_user(message))


async def show_modes(message, u):
    cur = u.get("mode") or "assistant"
    rows = [[(("✅ " if k == cur else "") + v[0], f"mode:{k}", GREEN if k == cur else None)] for k, v in routing.MODES.items()]
    await message.answer(tr(L(u), "mode_pick", cur=routing.MODES[cur][0]), reply_markup=ikb(rows))


@router.callback_query(F.data.startswith("mode:"))
async def mode_set(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    key = cb.data.split(":", 1)[1]
    if not u or key not in routing.MODES:
        return await cb.answer()
    db.update(u["user_id"], mode=key)
    await cb.answer(tr(L(u), "set"))
    rows = [[(("✅ " if k == key else "") + v[0], f"mode:{k}", GREEN if k == key else None)] for k, v in routing.MODES.items()]
    try:
        await cb.message.edit_text(tr(L(u), "mode_pick", cur=routing.MODES[key][0]), reply_markup=ikb(rows))
    except TelegramBadRequest:
        pass


@router.message(Command("lang"))
async def lang_cmd(message: Message):
    await show_lang(message, get_user(message))


async def show_lang(message, u):
    ui = [(("✅ " if k == L(u) else "") + v, f"uilang:{k}", None) for k, v in UI_LANGS.items()]
    cur = u.get("reply_lang") or "auto"
    rl = [(("✅ " if k == cur else "") + v, f"rlang:{k}", None) for k, v in REPLY_LANGS.items()]
    rows = [ui[i:i + 2] for i in range(0, len(ui), 2)]
    await message.answer(tr(L(u), "lang_pick"), reply_markup=ikb(rows))
    await message.answer(tr(L(u), "rlang_pick", cur=REPLY_LANGS.get(cur, cur)), reply_markup=ikb([rl[i:i + 3] for i in range(0, len(rl), 3)]))


@router.callback_query(F.data.startswith(("uilang:", "rlang:")))
async def lang_set(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    kind, code = cb.data.split(":", 1)
    if not u:
        return await cb.answer()
    if kind == "uilang" and code in UI_LANGS:
        db.update(u["user_id"], lang=code)
        await cb.message.answer(tr(code, "set"), reply_markup=main_kb(code))
    elif kind == "rlang" and code in REPLY_LANGS:
        db.update(u["user_id"], reply_lang=code)
    await cb.answer(tr(L(u), "set"))


@router.callback_query(F.data.startswith("open:"))
async def open_cb(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    await cb.answer()
    if not u:
        return
    what = cb.data.split(":", 1)[1]
    if what == "model":
        await show_models(cb.message, u)
    elif what == "plan":
        await show_plans(cb.message, u)
    elif what == "lang":
        await show_lang(cb.message, u)


# ---------- профиль и подписка ----------

@router.message(Command("profile"))
async def profile_cmd(message: Message):
    await show_profile(message, get_user(message))


async def show_profile(message, u):
    lang, uid = L(u), u["user_id"]
    me = await message.bot.me()
    lim = lambda k: "∞" if plans.is_owner(uid) else f"{db.used(uid, k)}/{plans.limit_for(u, k)}"
    until = f"\n⏳ до {u['tier_until'][:10]}" if db.active_tier(u) != "free" else ""
    await message.answer(tr(lang, "profile", tier=tier_name(u), until=until, t=lim("text"), h=lim("heavy"), i=lim("image"),
                            bonus=u.get("bonus") or 0, ref=plans.REF_BONUS, link=f"https://t.me/{me.username}?start=ref_{uid}"))


@router.message(Command("plan", "buy", "vip"))
async def plan_cmd(message: Message):
    await show_plans(message, get_user(message))


async def show_plans(message, u):
    lang = L(u)
    lines = []
    for tier in ("plus", "pro"):
        lim = plans.LIMITS[tier]
        lines.append(f"<b>{tier.capitalize()}</b>: 💬 {lim['text']}/д · 🧩 {lim['heavy']}/д · 🎨 {lim['image']}/д")
    await message.answer(tr(lang, "plans") + "\n\n" + "\n".join(lines), reply_markup=plans_kb(lang))


@router.callback_query(F.data.startswith("plan:"))
async def plan_pick(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    tier = cb.data.split(":", 1)[1]
    await cb.answer()
    if not u or tier not in plans.BASE_STARS:
        return
    offs = plans.offers(tier)
    names = {"week": "7 д.", "m1": "1 мес", "m3": "3 мес", "m6": "6 мес", "m12": "12 мес"}
    lines = "\n".join(f"• {names[o['key']]}" + (f" (+{o['bonus']} д.)" if o["bonus"] else "") + " — "
                      + (f"<s>{o['old']}⭐</s> <b>{o['stars']}⭐</b> <i>-{o['off']}%</i>" if o["old"] else f"<b>{o['stars']}⭐</b>") for o in offs)
    rows = [[(f"{'✅ ' if o['key'] == 'm1' else '💳 '}{names[o['key']]} · {o['stars']}⭐", f"buy:{tier}:{o['days']}:{o['stars']}", GREEN)] for o in offs]
    await cb.message.answer(tr(L(u), "plan_term", tier=tier.capitalize(), lines=lines), reply_markup=ikb(rows))


@router.callback_query(F.data.startswith("buy:"))
async def buy(cb: CallbackQuery):
    u = db.user(cb.from_user.id)
    await cb.answer()
    try:
        _, tier, days, stars = cb.data.split(":")
        days, stars = int(days), int(stars)
    except ValueError:
        return
    if not u or not plans.find_offer(tier, days, stars):
        return
    lang = L(u)
    await cb.bot.send_invoice(cb.message.chat.id, title=tr(lang, "inv_t", tier=tier.capitalize(), days=days)[:32],
                              description=tr(lang, "inv_d", tier=tier.capitalize())[:255], payload=f"plan:{tier}:{days}:{stars}",
                              provider_token="", currency="XTR", prices=[LabeledPrice(label=f"{tier} {days}d", amount=stars)])


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    ok = False
    try:
        _, tier, days, stars = q.invoice_payload.split(":")
        ok = (q.currency == "XTR" and plans.find_offer(tier, int(days), int(stars)) is not None
              and q.total_amount == int(stars) and not (db.user(q.from_user.id) or {}).get("banned"))
    except ValueError:
        pass
    await q.answer(ok=ok, error_message=None if ok else "Offer changed, reopen the plans menu.")


@router.message(F.successful_payment)
async def paid(message: Message):
    sp = message.successful_payment
    u = get_user(message)
    try:
        _, tier, days, stars = sp.invoice_payload.split(":")
        days, stars = int(days), int(stars)
    except ValueError:
        return
    if stars != sp.total_amount or tier not in plans.BASE_STARS:
        return
    if db.add_payment(sp.telegram_payment_charge_id, u["user_id"], stars, tier, days):
        until = db.grant(u["user_id"], tier, days)
        for owner in config.OWNER_IDS:
            try:
                await message.bot.send_message(owner, f"💰 {stars}⭐ · {tier} {days}д · {u['user_id']} @{u.get('username')}")
            except Exception:
                pass
        await message.answer(tr(L(u), "paid", tier=tier.capitalize(), until=until[:10]))


# ---------- картинки и файлы ----------

@router.message(Command("img", "image"))
async def img_cmd(message: Message, command: CommandObject):
    u = get_user(message)
    if command.args:
        return await make_image(message, u, command.args)
    PENDING[u["user_id"]] = "img"
    await message.answer(tr(L(u), "ask_img"))


async def make_image(message, u, prompt):
    async def work(status):
        en, _ = await providers.run_chain(routing.MODELS["fast"][1], [("user", prompt)],
                                          system="Rewrite the user's idea as one vivid, detailed English prompt for an image generator. Output only the prompt.",
                                          max_tokens=200) if not prompt.isascii() or len(prompt) < 40 else (prompt, "")
        try:
            raw, used = await providers.gen_image(en)
        except providers.ProviderError as e:
            plans.refund(u, "day", "image")
            await status.edit_text(tr(L(u), "img_fail", e=str(e)[:150]), parse_mode=None)
            return
        await message.answer_photo(BufferedInputFile(raw, "image.png"), caption=f"🎨 {prompt[:200]}")
        await status.delete()
    await run_task(message, u, "image", work, "drawing")


@router.message(Command("file"))
async def file_cmd(message: Message, command: CommandObject):
    u = get_user(message)
    if command.args:
        return await make_file(message, u, command.args)
    PENDING[u["user_id"]] = "file"
    await message.answer(tr(L(u), "ask_file"))


async def make_file(message, u, prompt):
    async def work(status):
        reply, _ = await providers.run_chain(routing.MODELS["smart"][1], [("user", prompt)], system=filegen.SYSTEM, max_tokens=4096)
        try:
            name, raw = filegen.build(reply)
        except Exception as e:
            await status.edit_text(tr(L(u), "file_fail", e=str(e)[:150]), parse_mode=None)
            plans.refund(u, "day", "heavy")
            return
        await message.answer_document(BufferedInputFile(raw, name), caption=tr(L(u), "sent_file", name=name))
        await status.delete()
    await run_task(message, u, "heavy", work, "making")


# ---------- медиа ----------

@router.message(F.voice | F.audio)
async def on_voice(message: Message):
    u = get_user(message)
    m = message.voice or message.audio

    async def work(status):
        raw = await download(message.bot, m.file_id, m.file_size)
        if raw is None:
            return await status.edit_text(tr(L(u), "too_big"))
        mime = getattr(m, "mime_type", None) or "audio/ogg"
        text = await providers.transcribe(raw, "voice.ogg" if message.voice else (getattr(m, "file_name", None) or "audio.mp3"), mime)
        if not text:
            return await status.edit_text(tr(L(u), "empty_voice"))
        await status.edit_text(tr(L(u), "transcript", t=text[:3500].replace("<", "‹")))
        st2 = await message.answer(tr(L(u), "thinking"))
        await chat_reply(message, u, st2, text)
    await run_task(message, u, "heavy", work, "transcribing")


@router.message(F.photo)
async def on_photo(message: Message):
    u = get_user(message)

    async def work(status):
        ph = message.photo[-1]
        raw = await download(message.bot, ph.file_id, ph.file_size)
        if raw is None:
            return await status.edit_text(tr(L(u), "too_big"))
        q = message.caption or "Describe this image in detail and answer any question implied by it. If there is text, transcribe it."
        await chat_reply(message, u, status, q, media=[("image/jpeg", raw)], remember=f"[photo] {message.caption or ''}")
    await run_task(message, u, "heavy", work, "looking")


async def _video_frames(raw, suffix=".mp4"):
    """Запасной путь для больших видео: кадры раз в ~секунду + звук → текст. Нужен ffmpeg."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in" + suffix)
        open(src, "wb").write(raw)
        frames_cmd = ["ffmpeg", "-y", "-i", src, "-vf", "fps=1/3,scale=640:-2", "-frames:v", "6", os.path.join(d, "f%02d.jpg")]
        audio = os.path.join(d, "a.mp3")
        for cmd in (frames_cmd, ["ffmpeg", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", audio]):
            p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(p.wait(), 120)
        media = [("image/jpeg", open(os.path.join(d, f), "rb").read()) for f in sorted(os.listdir(d)) if f.startswith("f") and f.endswith(".jpg")]
        speech = ""
        if os.path.exists(audio) and os.path.getsize(audio) > 2000:
            try:
                speech = await providers.transcribe(open(audio, "rb").read(), "a.mp3", "audio/mpeg")
            except providers.ProviderError:
                pass
        return media, speech


@router.message(F.video | F.video_note | F.animation)
async def on_video(message: Message):
    u = get_user(message)
    v = message.video or message.video_note or message.animation

    async def work(status):
        raw = await download(message.bot, v.file_id, v.file_size)
        if raw is None:
            return await status.edit_text(tr(L(u), "too_big"))
        q = message.caption or "Describe what happens in this video, summarize what is said, and answer any question implied by it."
        if len(raw) <= config.INLINE_LIMIT and providers.pool("gemini").keys:
            try:
                return await chat_reply(message, u, status, q, media=[("video/mp4", raw)], remember=f"[video] {message.caption or ''}")
            except providers.ProviderError:
                pass
        media, speech = await _video_frames(raw)
        extra = f"\n\nAudio transcript of the video:\n{speech}" if speech else ""
        if not media and not speech:
            raise providers.ProviderError(0, "не удалось разобрать видео")
        await chat_reply(message, u, status, f"{q}\n\n(Below are key frames{' and the audio transcript' if speech else ''} of the video.){extra}",
                         media=media or None, remember=f"[video] {message.caption or ''}")
    await run_task(message, u, "heavy", work, "video_note")


@router.message(F.document)
async def on_document(message: Message):
    u = get_user(message)
    d = message.document
    ext = (d.file_name or "").rsplit(".", 1)[-1].lower()

    async def work(status):
        raw = await download(message.bot, d.file_id, d.file_size)
        if raw is None:
            return await status.edit_text(tr(L(u), "too_big"))
        q = message.caption or "Summarize this document and highlight the key points."
        if ext in TEXT_EXT:
            body = raw.decode("utf-8", "ignore")[:60000]
            return await chat_reply(message, u, status, f"{q}\n\n--- {d.file_name} ---\n{body}", remember=f"[file {d.file_name}] {q}")
        if ext == "docx":
            from docx import Document
            body = "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)[:60000]
            return await chat_reply(message, u, status, f"{q}\n\n--- {d.file_name} ---\n{body}", remember=f"[file {d.file_name}] {q}")
        if ext == "pdf" and len(raw) <= config.INLINE_LIMIT:
            return await chat_reply(message, u, status, q, media=[("application/pdf", raw)], remember=f"[pdf {d.file_name}] {q}")
        if (d.mime_type or "").startswith("image/"):
            return await chat_reply(message, u, status, q, media=[(d.mime_type, raw)], remember=f"[image] {q}")
        if (d.mime_type or "").startswith(("audio/", "video/")):
            text = await providers.transcribe(raw, d.file_name or "a.mp3", d.mime_type)
            return await chat_reply(message, u, status, f"{q}\n\nTranscript:\n{text}", remember=f"[media] {q}")
        await status.edit_text(tr(L(u), "not_text"))
    await run_task(message, u, "heavy", work, "looking")


# ---------- текст и кнопки ----------

def _is(text, key):
    return text in all_variants(key)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    u = get_user(message)
    text, uid = message.text, u["user_id"]
    for key, fn in (("b_new", new_chat), ("b_me", profile_cmd), ("b_plan", plan_cmd), ("b_lang", lang_cmd),
                    ("b_model", model_cmd), ("b_mode", mode_cmd)):
        if _is(text, key):
            PENDING.pop(uid, None)
            return await fn(message)
    if _is(text, "b_img"):
        PENDING[uid] = "img"
        return await message.answer(tr(L(u), "ask_img"))
    if _is(text, "b_file"):
        PENDING[uid] = "file"
        return await message.answer(tr(L(u), "ask_file"))
    if _is(text, "b_chat"):
        PENDING.pop(uid, None)
        return await message.answer("💬", reply_markup=main_kb(L(u)))
    pend = PENDING.pop(uid, None)
    if pend == "img":
        return await make_image(message, u, text)
    if pend == "file":
        return await make_file(message, u, text)

    async def work(status):
        await chat_reply(message, u, status, text)
    await run_task(message, u, "text", work)


@router.message(~F.text & ~F.successful_payment)
async def on_other(message: Message):
    u = get_user(message)
    await message.answer(tr(L(u), "not_text"))


# ---------- владелец ----------

def owner(message):
    return plans.is_owner(message.from_user.id)


@router.message(Command("stats"))
async def stats_cmd(message: Message):
    if owner(message):
        s = db.stats()
        await message.answer(f"📊 Пользователей: {s['users']}\n🟢 Активных сегодня: {s['active_today']}\n💬 Запросов сегодня: {s['requests_today']}\n"
                             f"💎 Подписчиков: {s['subs']}\n💰 Платежей: {s['payments']} на {s['stars']}⭐")


@router.message(Command("keys"))
async def keys_cmd(message: Message):
    """Состояние всех ключей (без самих ключей) + живая проверка."""
    if not owner(message):
        return
    lines = ["🔑 <b>Ключи</b>"]
    for name, p in POOLS.items():
        if not p.keys:
            lines.append(f"• {name}: ключей нет")
            continue
        try:
            res = await providers.ping(name)
        except Exception as e:
            res = [(0, str(e)[:60])] * len(p.keys)
        for (label, state, used, errs), (st, txt) in zip(p.status(), res):
            lines.append(f"• {label}: {'✅' if st == 200 else '❌'} {txt[:60]} · {state} · запросов {used}")
    await message.answer("\n".join(lines))


@router.message(Command("grant"))
async def grant_cmd(message: Message, command: CommandObject):
    if not owner(message):
        return
    try:
        uid, tier, days = (command.args or "").split()
        assert tier in plans.BASE_STARS and int(uid) and int(days)
    except Exception:
        return await message.answer("/grant <user_id> <plus|pro> <дней>")
    if not db.user(int(uid)):
        return await message.answer("Пользователь не найден")
    await message.answer(f"✅ {tier} до {db.grant(int(uid), tier, int(days))[:10]}")


@router.message(Command("ban", "unban"))
async def ban_cmd(message: Message, command: CommandObject):
    if not owner(message) or not (command.args or "").strip().isdigit():
        return
    db.update(int(command.args), banned=1 if message.text.startswith("/ban") else 0)
    await message.answer("✅")


@router.message(Command("sale"))
async def sale_cmd(message: Message, command: CommandObject):
    if owner(message):
        if (command.args or "").strip().isdigit():
            db.set_setting("sale_pct", min(90, int(command.args)))
        await message.answer(f"🏷 Скидка: {plans.sale()}%")


@router.message(Command("refund"))
async def refund_cmd(message: Message, command: CommandObject):
    if not owner(message):
        return
    p = db.payment((command.args or "").strip())
    if not p or p["status"] != "paid":
        return await message.answer("Платёж не найден или уже возвращён")
    try:
        await message.bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=p["charge_id"])
    except Exception as e:
        return await message.answer(f"⚠️ {str(e)[:150]}")
    db.mark_refunded(p["charge_id"])
    u = db.user(p["user_id"]) or {}
    from datetime import datetime, timedelta
    try:
        until = datetime.fromisoformat(u["tier_until"]) - timedelta(days=p["days"])
        db.update(p["user_id"], tier_until=until.isoformat(timespec="seconds"))
    except Exception:
        pass
    await message.answer("↩️ Возврат выполнен, срок уменьшен")


@router.message(Command("broadcast"))
async def broadcast_cmd(message: Message, command: CommandObject):
    if not owner(message):
        return
    src = message.reply_to_message
    if not src and not command.args:
        return await message.answer("Ответьте командой /broadcast на сообщение или напишите /broadcast текст")
    sent = failed = 0
    for uid in db.audience():
        try:
            if src:
                await message.bot.copy_message(uid, src.chat.id, src.message_id)
            else:
                await message.bot.send_message(uid, command.args)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    await message.answer(f"📨 Доставлено {sent}, ошибок {failed}")


async def main():
    if not config.BOT_TOKEN:
        raise SystemExit("Нет AI_BOT_TOKEN в .env")
    db.init()
    session = AiohttpSession(proxy=config.PROXY) if config.PROXY else None
    bot = Bot(config.BOT_TOKEN, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    me = await bot.me()
    print(f"[AI] @{me.username} запущен; ключей: " + ", ".join(f"{k}={len(v.keys)}" for k, v in POOLS.items()))
    try:
        await dp.start_polling(bot)
    finally:
        await providers.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
