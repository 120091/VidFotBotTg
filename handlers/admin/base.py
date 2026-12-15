"""Общее для GOD PANEL. Доступ — только ID из config.ADMIN_IDS."""
from aiogram import F, Router
from aiogram.fsm.state import State, StatesGroup

from config import ADMIN_IDS
from database.db import add_admin_log
from handlers.common import kb, esc  # noqa: F401

PAGE = 8


def new_router():
    """Роутер, в который попадают ТОЛЬКО события от администраторов."""
    r = Router()
    r.message.filter(F.from_user.id.in_(ADMIN_IDS))
    r.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))
    return r


def back_row(target="god_home", text="⬅️ Назад"):
    """Навигация в админке: синие «Назад» и «Панель», остальные кнопки без цвета."""
    if target != "god_home":
        return [(text, target, "primary"), ("🏠 Панель", "god_home", "primary")]
    return [("🏠 Панель", "god_home", "primary")]


def confirm_kb(yes, no="god_home", yes_text="✅ Подтвердить"):
    return kb([[(yes_text, yes), ("✖️ Отмена", no)]])


def audit(obj, action, target="", details="", result="ok"):
    """obj — Message или CallbackQuery от администратора."""
    add_admin_log(obj.from_user.id, action, details=details, target=target, result=result)


def pager(prefix, page, has_next):
    row = []
    if page > 0:
        row.append(("◀️", f"{prefix}{page - 1}"))
    if has_next:
        row.append(("▶️", f"{prefix}{page + 1}"))
    return row


class S(StatesGroup):
    # пользователи
    search = State()
    amount = State()
    vip_days = State()
    streak_days = State()
    title_text = State()
    archive_import = State()
    # настройки
    setting = State()
    sticker = State()
    mod_chat = State()
    # задания
    t_title = State()
    t_chat = State()
    t_reward = State()
    t_desc = State()
    t_edit = State()
    sub_note = State()
    # события
    e_title = State()
    e_mult = State()
    # тексты бота
    tx_edit = State()
    e_start = State()
    e_end = State()
    e_desc = State()
    # рефералы / промо / пакеты
    ms_new = State()
    promo_new = State()
    pr_code = State()
    pr_nc = State()
    pr_vip = State()
    pr_limit = State()
    pr_days = State()
    pr_edit = State()
    pkg_new = State()
    pkg_edit = State()
    dn_new = State()
    dn_edit = State()
    dn_rate = State()
    # расширения
    ext_edit = State()
    ap_edit = State()
    dm_text = State()
    # рассылка
    bc_msg = State()
    bc_btn = State()
    # поддержка
    tk_reply = State()
    # зеркала
    mirror_note = State()
