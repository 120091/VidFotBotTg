"""Общие объекты основного бота. Токены читаются только из .env."""
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, MIRROR_BOT_TOKENS
from services import botpool

if not BOT_TOKEN:
    raise RuntimeError("В файле .env нет BOT_TOKEN. Скопируй .env.example в .env и заполни.")

bot = botpool.make_bot(BOT_TOKEN)
botpool.register(bot, primary=True)

mirror_bots = []
for _tok in MIRROR_BOT_TOKENS:
    if _tok == BOT_TOKEN:
        continue
    _b = botpool.make_bot(_tok)
    botpool.register(_b)
    mirror_bots.append(_b)

dp = Dispatcher(storage=MemoryStorage())
