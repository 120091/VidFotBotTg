"""Интерфейс бота на 5 языках. Сам ИИ отвечает на любом (см. reply_lang)."""
UI_LANGS = {"ru": "🇷🇺 Русский", "en": "🇬🇧 English", "es": "🇪🇸 Español", "de": "🇩🇪 Deutsch", "tr": "🇹🇷 Türkçe"}
# языки ответов ИИ: код → название для подсказки модели
REPLY_LANGS = {"auto": "🌐 Auto", "ru": "Русский", "en": "English", "es": "Español", "de": "Deutsch", "tr": "Türkçe",
               "uk": "Українська", "kk": "Қазақша", "uz": "Oʻzbekcha", "fr": "Français", "it": "Italiano",
               "pt": "Português", "pl": "Polski", "ar": "العربية", "zh": "中文", "ja": "日本語", "ko": "한국어",
               "hi": "हिन्दी", "id": "Indonesia"}

S = {
 "ru": {
  "hello": "✦ <b>{brand}</b> ✦\n<i>Нейросеть в Telegram: текст, голос, фото, видео, файлы и картинки</i>\n\n<blockquote expandable>• Пиши текстом или голосом\n• Отправь фото, видео или кружок — разберу\n• /img — нарисую картинку\n• /file — сделаю файл (PDF, Word, Excel…)\n• /model — выбор модели, /mode — режим\n• Отвечаю на твоём языке</blockquote>\n\n🎟 Тариф: <b>{tier}</b>\n💬 Сообщений сегодня: <b>{text}</b>",
  "b_chat": "💬 Чат", "b_img": "🎨 Картинка", "b_file": "📄 Файл", "b_model": "🤖 Модель", "b_mode": "🎭 Режим",
  "b_plan": "💎 Подписка", "b_me": "👤 Профиль", "b_lang": "🌐 Язык", "b_new": "🧹 Новый диалог",
  "thinking": "💭 Думаю…", "transcribing": "🎙 Слушаю…", "looking": "👁 Смотрю…", "drawing": "🎨 Рисую…", "making": "📄 Готовлю файл…",
  "limit": "⛔ Лимит на сегодня исчерпан ({kind}). Он обновится в 00:00 UTC.\n\nС подпиской лимиты в разы выше 👇",
  "ask_img": "🎨 Опиши картинку одним сообщением.", "ask_file": "📄 Опиши, какой файл нужен (например: «резюме в PDF для дизайнера» или «таблица расходов в Excel»).",
  "need_text": "Напиши текст запроса.", "err": "⚠️ Не получилось: {e}\nПопробуй ещё раз или выбери другую модель.",
  "no_keys": "⚠️ ИИ временно недоступен. Мы уже чиним.", "busy": "⏳ Подожди, я ещё отвечаю на предыдущее.",
  "model_pick": "🤖 <b>Выбор модели</b>\nСейчас: <b>{cur}</b>", "mode_pick": "🎭 <b>Режим</b>\nСейчас: <b>{cur}</b>",
  "lang_pick": "🌐 Язык интерфейса:", "rlang_pick": "💬 На каком языке отвечать ИИ?\nСейчас: <b>{cur}</b>",
  "locked": "🔒 Эта модель доступна на тарифе {tier}.", "set": "✅ Готово",
  "new_done": "🧹 Диалог очищен.", "too_big": "⚠️ Файл больше 19 МБ — Telegram не даёт ботам его скачать.",
  "transcript": "🎙 <i>{t}</i>", "empty_voice": "Не расслышал. Скажи ещё раз?", "banned": "⛔ Доступ закрыт.",
  "profile": "👤 <b>Профиль</b>\n\n🎟 Тариф: <b>{tier}</b>{until}\n💬 Текст: {t}\n🧩 Голос/фото/видео/файлы: {h}\n🎨 Картинки: {i}\n🎁 Бонусных запросов: {bonus}\n\n👥 Твоя ссылка (+{ref} запросов за друга):\n{link}",
  "plans": "💎 <b>Подписка</b>\n\n<b>Plus</b> — больше лимитов + умные модели\n<b>Pro</b> — максимум лимитов + модель с рассуждением\n\nВыбери тариф:",
  "plan_term": "💎 <b>{tier}</b> — выбери срок:\n\n{lines}\n\n<i>Покупка продлевает срок. Оплата Telegram Stars.</i>",
  "paid": "✅ Оплачено! Тариф <b>{tier}</b> до {until}.", "refunded": "↩️ Платёж возвращён, тариф отключён.",
  "inv_t": "{tier} на {days} дн.", "inv_d": "Подписка {tier}: повышенные лимиты и лучшие модели",
  "tier_free": "Free", "tier_plus": "Plus", "tier_pro": "Pro", "kind_text": "сообщения", "kind_heavy": "голос/фото/видео/файлы", "kind_image": "картинки",
  "img_fail": "⚠️ Генерация картинок сейчас недоступна: {e}", "file_fail": "⚠️ Не вышло собрать файл: {e}",
  "sent_file": "📎 Готово: {name}", "video_note": "🎞 Анализирую видео…",
  "not_text": "Не понимаю такой формат. Пришли текст, голос, фото, видео, кружок или документ.",
 },
 "en": {
  "hello": "✦ <b>{brand}</b> ✦\n<i>AI in Telegram: text, voice, photos, video, files and images</i>\n\n<blockquote expandable>• Write or speak to me\n• Send a photo, video or video note — I'll analyze it\n• /img — I'll draw a picture\n• /file — I'll make a file (PDF, Word, Excel…)\n• /model — pick a model, /mode — a mode\n• I answer in your language</blockquote>\n\n🎟 Plan: <b>{tier}</b>\n💬 Messages today: <b>{text}</b>",
  "b_chat": "💬 Chat", "b_img": "🎨 Image", "b_file": "📄 File", "b_model": "🤖 Model", "b_mode": "🎭 Mode",
  "b_plan": "💎 Subscription", "b_me": "👤 Profile", "b_lang": "🌐 Language", "b_new": "🧹 New chat",
  "thinking": "💭 Thinking…", "transcribing": "🎙 Listening…", "looking": "👁 Looking…", "drawing": "🎨 Drawing…", "making": "📄 Preparing file…",
  "limit": "⛔ Daily limit reached ({kind}). Resets at 00:00 UTC.\n\nSubscriptions raise limits a lot 👇",
  "ask_img": "🎨 Describe the picture in one message.", "ask_file": "📄 Describe the file you need (e.g. “a designer résumé as PDF” or “expense table in Excel”).",
  "need_text": "Please write your request.", "err": "⚠️ Failed: {e}\nTry again or pick another model.",
  "no_keys": "⚠️ AI is temporarily unavailable.", "busy": "⏳ Please wait, I'm still answering the previous one.",
  "model_pick": "🤖 <b>Model</b>\nCurrent: <b>{cur}</b>", "mode_pick": "🎭 <b>Mode</b>\nCurrent: <b>{cur}</b>",
  "lang_pick": "🌐 Interface language:", "rlang_pick": "💬 Which language should the AI reply in?\nCurrent: <b>{cur}</b>",
  "locked": "🔒 This model needs the {tier} plan.", "set": "✅ Done",
  "new_done": "🧹 Chat cleared.", "too_big": "⚠️ File is over 19 MB — Telegram doesn't let bots download it.",
  "transcript": "🎙 <i>{t}</i>", "empty_voice": "Couldn't hear that. Try again?", "banned": "⛔ Access denied.",
  "profile": "👤 <b>Profile</b>\n\n🎟 Plan: <b>{tier}</b>{until}\n💬 Text: {t}\n🧩 Voice/photo/video/files: {h}\n🎨 Images: {i}\n🎁 Bonus requests: {bonus}\n\n👥 Your link (+{ref} requests per friend):\n{link}",
  "plans": "💎 <b>Subscription</b>\n\n<b>Plus</b> — higher limits + smart models\n<b>Pro</b> — max limits + reasoning model\n\nChoose a plan:",
  "plan_term": "💎 <b>{tier}</b> — choose a term:\n\n{lines}\n\n<i>Buying extends your term. Paid with Telegram Stars.</i>",
  "paid": "✅ Paid! Plan <b>{tier}</b> until {until}.", "refunded": "↩️ Payment refunded, plan removed.",
  "inv_t": "{tier} for {days} days", "inv_d": "{tier} plan: higher limits and better models",
  "tier_free": "Free", "tier_plus": "Plus", "tier_pro": "Pro", "kind_text": "messages", "kind_heavy": "voice/photo/video/files", "kind_image": "images",
  "img_fail": "⚠️ Image generation is unavailable right now: {e}", "file_fail": "⚠️ Couldn't build the file: {e}",
  "sent_file": "📎 Done: {name}", "video_note": "🎞 Analyzing video…",
  "not_text": "I can't read this format. Send text, voice, a photo, video, video note or a document.",
 },
}
# остальные языки интерфейса: переопределяем только ключевые строки, остальное — английский
S["es"] = dict(S["en"], hello="✦ <b>{brand}</b> ✦\n<i>IA en Telegram: texto, voz, fotos, vídeo, archivos e imágenes</i>\n\n🎟 Plan: <b>{tier}</b>\n💬 Mensajes hoy: <b>{text}</b>",
               b_chat="💬 Chat", b_img="🎨 Imagen", b_file="📄 Archivo", b_model="🤖 Modelo", b_mode="🎭 Modo", b_plan="💎 Suscripción",
               b_me="👤 Perfil", b_lang="🌐 Idioma", b_new="🧹 Nuevo chat", thinking="💭 Pensando…", set="✅ Listo",
               limit="⛔ Límite diario alcanzado ({kind}). Se reinicia a las 00:00 UTC.")
S["de"] = dict(S["en"], hello="✦ <b>{brand}</b> ✦\n<i>KI in Telegram: Text, Sprache, Fotos, Video, Dateien und Bilder</i>\n\n🎟 Tarif: <b>{tier}</b>\n💬 Nachrichten heute: <b>{text}</b>",
               b_chat="💬 Chat", b_img="🎨 Bild", b_file="📄 Datei", b_model="🤖 Modell", b_mode="🎭 Modus", b_plan="💎 Abo",
               b_me="👤 Profil", b_lang="🌐 Sprache", b_new="🧹 Neuer Chat", thinking="💭 Denke nach…", set="✅ Fertig",
               limit="⛔ Tageslimit erreicht ({kind}). Reset um 00:00 UTC.")
S["tr"] = dict(S["en"], hello="✦ <b>{brand}</b> ✦\n<i>Telegram'da yapay zekâ: metin, ses, fotoğraf, video, dosya ve görsel</i>\n\n🎟 Plan: <b>{tier}</b>\n💬 Bugünkü mesaj: <b>{text}</b>",
               b_chat="💬 Sohbet", b_img="🎨 Görsel", b_file="📄 Dosya", b_model="🤖 Model", b_mode="🎭 Mod", b_plan="💎 Abonelik",
               b_me="👤 Profil", b_lang="🌐 Dil", b_new="🧹 Yeni sohbet", thinking="💭 Düşünüyorum…", set="✅ Tamam",
               limit="⛔ Günlük limit doldu ({kind}). 00:00 UTC'de yenilenir.")


def tr(lang, key, **kw):
    text = S.get(lang, S["en"]).get(key) or S["en"].get(key) or key
    try:
        return text.format(**kw) if kw else text
    except (KeyError, IndexError):
        return text


def all_variants(key):
    """Тексты кнопок на всех языках — чтобы нажатие работало независимо от языка."""
    return {S[l][key] for l in S if key in S[l]}


def guess(code):
    c = (code or "en").split("-")[0].lower()
    return c if c in S else ("ru" if c in ("uk", "be", "kk", "uz", "ky") else "en")
