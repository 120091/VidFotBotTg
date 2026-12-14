"""Конфигурация NEXORA.

Секреты (токены) берутся ТОЛЬКО из файла .env — в код их писать нельзя.
Всё, что связано с экономикой (цены, награды, множители, пакеты NC и т.д.),
хранится в базе данных и меняется из GOD PANEL (/admin).
Значения ниже — это стартовые значения по умолчанию.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")


def _int_list(raw):
    out = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.append(int(part))
    return out


# ---------- токены ----------
BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
PAY_BOT_TOKEN = (os.getenv("PAY_BOT_TOKEN") or "").strip()

# Токены зеркал основного бота (через запятую). Только в .env!
MIRROR_BOT_TOKENS = [
    t.strip() for t in (os.getenv("MIRROR_BOT_TOKENS") or "").split(",") if t.strip()
]

# Прокси для Telegram (если api.telegram.org заблокирован у провайдера), например
# socks5://127.0.0.1:10808 или http://127.0.0.1:10809 . Только в .env!
TELEGRAM_PROXY = (os.getenv("TELEGRAM_PROXY") or "").strip()

PAY_BOT_USERNAME = (os.getenv("PAY_BOT_USERNAME") or "PayNexora_bot").lstrip("@")

# Crypto Pay (@CryptoBot): токен приложения — только в .env. Деньги идут на кошелёк владельца.
CRYPTO_PAY_TOKEN = (os.getenv("CRYPTO_PAY_TOKEN") or "").strip()
CRYPTO_PAY_TESTNET = (os.getenv("CRYPTO_PAY_TESTNET") or "").strip().lower() in ("1", "true", "yes")

# ID основного бота — это число до двоеточия в токене.
PRIMARY_BOT_ID = int(BOT_TOKEN.split(":")[0]) if ":" in BOT_TOKEN and \
    BOT_TOKEN.split(":")[0].isdigit() else 0

# ---------- администраторы ----------
# Доступ к GOD PANEL, модерации и платёжным командам — только этим ID.
# Укажи ID владельцев через ADMIN_IDS в .env (через запятую); публичный код не хранит личные ID.
ADMIN_IDS = set(_int_list(os.getenv("ADMIN_IDS")))
# Владельцы (из .env/config) — только они назначают и снимают админов.
# ADMIN_IDS дальше пополняется админами из базы (общий изменяемый набор).
OWNER_IDS = frozenset(ADMIN_IDS)

# ---------- базы данных ----------
DB_NAME = Path(os.getenv("NEXORA_DB") or BASE_DIR / "nexora.db")
PAY_DB_NAME = Path(os.getenv("NEXORA_PAY_DB") or BASE_DIR / "nexora_pay.db")
# Vercel Functions have an ephemeral filesystem: set these to a managed PostgreSQL URL.
# Main, Pay and AI use separate PostgreSQL schemas on the same Neon project by default.
NEXORA_DATABASE_URL = (os.getenv("NEXORA_DATABASE_URL") or "").strip()
PAY_DATABASE_URL = (os.getenv("PAY_DATABASE_URL") or NEXORA_DATABASE_URL).strip()
AI_DATABASE_URL = (os.getenv("AI_DATABASE_URL") or NEXORA_DATABASE_URL).strip()
BACKUP_DIR = Path(os.getenv("NEXORA_BACKUP_DIR") or BASE_DIR / "backups")

# ---------- стартовые значения экономики ----------
START_BONUS = 100
REFERRAL_BONUS = 1

PHOTO_REWARD = 5
VIDEO_REWARD = 8

PHOTO_PRICE = 8
VIDEO_PRICE = 10

VIEW_HISTORY_LIMIT = 20

# Задание, которое было в старой версии: переносится в базу один раз
# (с тем же номером, чтобы не потерять историю выполнения).
LEGACY_TASKS = {
    1: {
        "title": "Подписаться на канал @qmqmqmqmqmqmqmqmqmq",
        "chat_id": -1004405432169,
        "reward": 100,
    },
}
