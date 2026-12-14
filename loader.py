"""Общие объекты основного бота. Токены читаются только из .env."""
from aiogram import Dispatcher
from config import BOT_TOKEN, MIRROR_BOT_TOKENS
from database.db import get_connection
from database.fsm_storage import DatabaseFSMStorage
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

dp = Dispatcher(storage=DatabaseFSMStorage(get_connection))
