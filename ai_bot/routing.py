"""Каталог моделей, режимы (системные подсказки) и цепочки запасных вариантов."""
import config

# ключ → (название для кнопки, цепочка [(провайдер, модель), …])
MODELS = {
    "auto":   ("⚡ Авто", [("gemini", config.GEMINI_MAIN), ("groq", config.GROQ_SMART), ("nvidia", config.NVIDIA_TEXT), ("groq", config.GROQ_FAST)]),
    "fast":   ("🚀 Быстрая", [("groq", config.GROQ_FAST), ("gemini", config.GEMINI_LITE), ("groq", config.GROQ_SMART)]),
    "smart":  ("🧠 Умная", [("groq", config.GROQ_SMART), ("gemini", config.GEMINI_MAIN), ("nvidia", config.NVIDIA_TEXT)]),
    "gemini": ("✨ Gemini", [("gemini", config.GEMINI_MAIN), ("gemini", config.GEMINI_LITE), ("groq", config.GROQ_SMART)]),
    "nvidia": ("🟢 NVIDIA", [("nvidia", config.NVIDIA_TEXT), ("groq", config.GROQ_SMART), ("gemini", config.GEMINI_MAIN)]),
    "think":  ("🔬 Рассуждающая", [("groq", config.GROQ_THINK), ("gemini", config.GEMINI_MAIN), ("groq", config.GROQ_SMART)]),
}
# зрение: у Gemini встроено; NVIDIA — только если задана модель в .env
VISION = [("gemini", config.GEMINI_MAIN), ("gemini", config.GEMINI_LITE), ("nvidia", config.NVIDIA_VISION)]

MODES = {
    "assistant": ("🤝 Помощник", "You are a smart, friendly, concise assistant."),
    "coder": ("💻 Программист", "You are a senior software engineer. Give correct, minimal, runnable code with brief explanations. Use code blocks."),
    "translator": ("🌍 Переводчик", "You are a professional translator. Translate the user's text accurately, preserving tone; if no target language is given, translate between the user's language and English. Output only the translation unless asked."),
    "teacher": ("🎓 Учитель", "You are a patient teacher. Explain step by step with simple examples, then check understanding with one short question."),
    "writer": ("✍️ Писатель", "You are a creative writer and editor. Write vivid, well-structured text and polish the user's drafts."),
    "analyst": ("📊 Аналитик", "You are a rigorous analyst. Structure answers, state assumptions, show reasoning and numbers, flag uncertainty."),
}


def system_prompt(mode, reply_lang, ui_lang, brand):
    from i18n import REPLY_LANGS
    base = MODES.get(mode, MODES["assistant"])[1]
    if reply_lang and reply_lang != "auto":
        lang = f"Always reply in {REPLY_LANGS.get(reply_lang, reply_lang)}."
    else:
        lang = ("Always reply in the same language the user writes in (if the message has no clear language, "
                f"use the language with code '{ui_lang}').")
    return (f"{base} You are the AI assistant inside the Telegram bot {brand}. {lang} "
            "Format with simple Markdown (bold, lists, code blocks); avoid tables and headings deeper than level 3. "
            "Be honest about uncertainty; never invent facts or links.")
