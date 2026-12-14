"""Настройки ИИ-бота. Всё секретное — только из .env (рядом с этим файлом или в папке выше)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")
load_dotenv(BASE.parent / ".env")          # на случай общего .env


def _list(name):
    return [x.strip() for x in (os.getenv(name) or "").replace("\n", ",").split(",") if x.strip()]


def _ids(name):
    out = set()
    for x in _list(name):
        if x.lstrip("-").isdigit():
            out.add(int(x))
    return out


BOT_TOKEN = os.getenv("AI_BOT_TOKEN", "")
OWNER_IDS = _ids("AI_OWNER_IDS") or _ids("ADMIN_IDS")
PROXY = os.getenv("TELEGRAM_PROXY") or None
DB_PATH = Path(os.getenv("AI_DB") or BASE / "ai_bot.db")

# Ключи (несколько через запятую — бот сам ротирует и обходит лимиты)
KEYS = {
    "groq": _list("GROQ_API_KEYS") or _list("GROQ_API_KEY"),
    "gemini": _list("GEMINI_API_KEYS") or _list("GEMINI_API_KEY"),
    "nvidia": _list("NVIDIA_API_KEYS") or _list("NVIDIA_API_KEY"),
}

# Модели. Названия у провайдеров меняются — любое можно переопределить в .env без правки кода.
GROQ_FAST = os.getenv("GROQ_FAST", "llama-3.1-8b-instant")
GROQ_SMART = os.getenv("GROQ_SMART", "llama-3.3-70b-versatile")
GROQ_THINK = os.getenv("GROQ_THINK", "openai/gpt-oss-120b")
GROQ_WHISPER = os.getenv("GROQ_WHISPER", "whisper-large-v3-turbo")
GEMINI_MAIN = os.getenv("GEMINI_MAIN", "gemini-3.8-flash")
GEMINI_LITE = os.getenv("GEMINI_LITE", "gemini-3.1-flash-lite")
GEMINI_IMAGE = os.getenv("GEMINI_IMAGE", "gemini-3.1-flash-image")   # в бесплатном тарифе Google недоступна
NVIDIA_TEXT = os.getenv("NVIDIA_TEXT", "meta/llama-3.3-70b-instruct")
NVIDIA_VISION = os.getenv("NVIDIA_VISION", "")                        # пусто = не использовать
NVIDIA_IMAGE = os.getenv("NVIDIA_IMAGE", "black-forest-labs/flux.1-schnell")

SUPPORT_USERNAME = os.getenv("AI_SUPPORT", "")
HISTORY_TURNS = int(os.getenv("AI_HISTORY_TURNS", "12"))
MAX_DOWNLOAD = 19 * 1024 * 1024               # лимит скачивания у Telegram Bot API — 20 МБ
INLINE_LIMIT = 14 * 1024 * 1024               # крупнее не отправляем в Gemini «как есть»
GLOBAL_CONCURRENCY = int(os.getenv("AI_CONCURRENCY", "8"))
