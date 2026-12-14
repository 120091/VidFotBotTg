"""Интерфейс без «лавины» сообщений: ответ на нажатие кнопки ОБНОВЛЯЕТ то же сообщение.

Как работает: на время обработки нажатия (callback) в контекст кладётся «слот»: чат и сообщение.
Первый текстовый ответ бота в этот чат (send_message) превращается в editMessageText того же сообщения.
Если править нельзя (сообщение с видео/фото, слишком старое, групповой чат, клавиатура «под вводом») —
бот просто отправляет новое сообщение, как раньше. Поэтому ничего не ломается.
"""
import contextvars
import datetime

from aiogram import BaseMiddleware
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, InlineKeyboardMarkup, Message

SLOT = contextvars.ContextVar("nx_edit_slot", default=None)


class EditSlotMiddleware(BaseMiddleware):
    """Outer-middleware для callback_query: открывает слот редактирования."""

    async def __call__(self, handler, event, data):
        slot = None
        if isinstance(event, CallbackQuery) and isinstance(event.message, Message):
            m = event.message
            if m.chat.type == "private" and m.text and m.from_user and m.from_user.is_bot:
                slot = {"chat_id": m.chat.id, "message_id": m.message_id, "used": False}
        token = SLOT.set(slot)
        try:
            return await handler(event, data)
        finally:
            SLOT.reset(token)


class EditInPlaceMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        slot = SLOT.get()
        if (slot and not slot["used"] and isinstance(method, SendMessage)
                and method.chat_id == slot["chat_id"]
                and method.reply_parameters is None
                and (method.reply_markup is None or isinstance(method.reply_markup, InlineKeyboardMarkup))):
            slot["used"] = True
            edit = EditMessageText(
                chat_id=slot["chat_id"], message_id=slot["message_id"], text=method.text,
                parse_mode=method.parse_mode, entities=method.entities,
                link_preview_options=method.link_preview_options, reply_markup=method.reply_markup)
            try:
                return await make_request(bot, edit)
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():       # «Обновить» без изменений — не плодим дубль
                    return Message(message_id=slot["message_id"], date=datetime.datetime.now(),
                                   chat=Chat(id=slot["chat_id"], type="private"), text=method.text)
                # иначе (нельзя править) — обычная отправка
            except Exception:
                pass
        return await make_request(bot, method)
