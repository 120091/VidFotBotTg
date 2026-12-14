"""GOD PANEL: промокоды, пакеты NC, пороги рефералов, награды топа."""
from datetime import datetime, timedelta

from aiogram import F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.db import DT_FMT, get_setting, conn_ctx, utcnow
from database.referrals import add_milestone, delete_milestone, get_milestones, update_milestone
from database.shop import add_package, delete_package, get_package, list_packages, update_package
from handlers.admin.base import S, audit, back_row, confirm_kb, new_router
from handlers.common import esc, kb, safe_edit

router = new_router()


# ================= пакеты NC =================

@router.callback_query(F.data == "god_pkgs")
async def pkgs_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = [[(f"{'🟢' if p['active'] else '⚪️'} {p['nc']} NC = {p['stars']}⭐", f"god_pk_{p['id']}")]
            for p in list_packages()]
    rows += [[("➕ Добавить пакет", "god_pk_new")], back_row("god_cfg_payments")]
    await safe_edit(callback.message, "📦 <b>Пакеты NC</b>\n\nИзменение цены действует сразу для новых покупок.", kb(rows))


@router.callback_query(F.data == "god_pk_new")
async def pkg_new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.pkg_new)
    await callback.answer()
    await callback.message.answer("Отправь: <code>NC STARS</code>, например <code>500 50</code>.")


@router.message(StateFilter(S.pkg_new), F.text)
async def pkg_new_save(message: Message, state: FSMContext):
    try:
        nc, stars = message.text.split()
        pid = add_package(nc, stars)
    except ValueError as e:
        await message.answer(f"⚠️ Формат: NC STARS. {e}")
        return
    await state.clear()
    audit(message, "package_add", str(pid), message.text)
    await message.answer("✅ Пакет добавлен.", reply_markup=kb([back_row("god_pkgs")]))


@router.callback_query(F.data.regexp(r"^god_pk_\d+$"))
async def pkg_view(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    p = get_package(callback.data.rsplit("_", 1)[1])
    if not p:
        await callback.answer("Не найден", show_alert=True)
        return
    await callback.answer()
    await safe_edit(callback.message, f"📦 Пакет #{p['id']}: <b>{p['nc']} NC = {p['stars']}⭐</b>\n"
                    f"Статус: {'активен' if p['active'] else 'скрыт'}",
                    kb([[("✏️ Изменить", f"god_pke_{p['id']}"),
                         ("⏸ Скрыть" if p["active"] else "▶️ Показать", f"god_pkt_{p['id']}")],
                        [("🗑 Удалить", f"god_pkd_{p['id']}")], back_row("god_pkgs")]))


@router.callback_query(F.data.regexp(r"^god_pkt_\d+$"))
async def pkg_toggle(callback: CallbackQuery, state: FSMContext):
    p = get_package(callback.data.rsplit("_", 1)[1])
    if p:
        update_package(p["id"], active=0 if p["active"] else 1)
        audit(callback, "package_toggle", str(p["id"]))
    callback.data = f"god_pk_{p['id']}" if p else "god_pkgs"
    await pkg_view(callback, state) if p else await pkgs_home(callback, state)


@router.callback_query(F.data.regexp(r"^god_pke_\d+$"))
async def pkg_edit(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.pkg_edit)
    await state.update_data(pid=int(callback.data.rsplit("_", 1)[1]))
    await callback.answer()
    await callback.message.answer("Новые значения: <code>NC STARS</code>.")


@router.message(StateFilter(S.pkg_edit), F.text)
async def pkg_edit_save(message: Message, state: FSMContext):
    pid = (await state.get_data()).get("pid")
    try:
        nc, stars = message.text.split()
        update_package(pid, nc=int(nc), stars=int(stars))
    except ValueError as e:
        await message.answer(f"⚠️ Формат: NC STARS. {e}")
        return
    await state.clear()
    audit(message, "package_edit", str(pid), message.text)
    await message.answer("✅ Сохранено.", reply_markup=kb([back_row("god_pkgs")]))


@router.callback_query(F.data.regexp(r"^god_pkd_\d+$"))
async def pkg_del(callback: CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message, "Удалить пакет? История платежей сохранится.",
                    confirm_kb(f"god_pkdy_{callback.data.rsplit(chr(95), 1)[1]}", "god_pkgs"))


@router.callback_query(F.data.regexp(r"^god_pkdy_\d+$"))
async def pkg_del_yes(callback: CallbackQuery, state: FSMContext):
    delete_package(callback.data.rsplit("_", 1)[1])
    audit(callback, "package_delete", callback.data.rsplit("_", 1)[1])
    await pkgs_home(callback, state)


# ================= пороги активности рефералов =================

@router.callback_query(F.data == "god_ms")
async def ms_home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    rows = [[(f"{'🟢' if m['active'] else '⚪️'} {m['photos']} фото + {m['videos']} видео → +{m['reward']} NC",
              f"god_mst_{m['id']}")] for m in get_milestones()]
    rows += [[("➕ Добавить порог", "god_ms_new")], back_row("god_cfg_referrals")]
    await safe_edit(
        callback.message,
        "🎯 <b>Пороги активности друга</b>\n\nКогда приглашённый посмотрит нужное число фото и видео "
        "(только реальные просмотры), пригласивший получает награду — один раз за порог.\n"
        "Нажми на порог, чтобы включить/выключить. Выданные награды не отзываются.", kb(rows))


@router.callback_query(F.data.regexp(r"^god_mst_\d+$"))
async def ms_toggle(callback: CallbackQuery, state: FSMContext):
    mid = int(callback.data.rsplit("_", 1)[1])
    m = next((x for x in get_milestones() if x["id"] == mid), None)
    if m:
        update_milestone(mid, active=0 if m["active"] else 1)
        audit(callback, "milestone_toggle", str(mid))
    await ms_home(callback, state)


@router.callback_query(F.data == "god_ms_new")
async def ms_new(callback: CallbackQuery, state: FSMContext):
    await state.set_state(S.ms_new)
    await callback.answer()
    await callback.message.answer("Отправь: <code>ФОТО ВИДЕО НАГРАДА_NC</code>, например <code>10 10 5</code>.")


@router.message(StateFilter(S.ms_new), F.text)
async def ms_new_save(message: Message, state: FSMContext):
    try:
        p, v, r = message.text.split()
        add_milestone(p, v, r)
    except ValueError as e:
        await message.answer(f"⚠️ Формат: ФОТО ВИДЕО НАГРАДА. {e}")
        return
    await state.clear()
    audit(message, "milestone_add", details=message.text)
    await message.answer("✅ Порог добавлен.", reply_markup=kb([back_row("god_ms")]))


# ================= награды топа =================

@router.callback_query(F.data == "god_awards")
async def awards(callback: CallbackQuery):
    await callback.answer()
    with conn_ctx() as c:
        rows = c.execute("SELECT * FROM weekly_awards ORDER BY id DESC LIMIT 15").fetchall()
    lines = [f"{r['period_key']} · #{r['rank']} · <code>{r['user_id']}</code> · {r['days']} дн." for r in rows]
    await safe_edit(
        callback.message,
        "🏅 <b>Награды топа авторов</b>\n\n"
        f"Победителей: {get_setting('top_vip_count')}, срок: {get_setting('top_vip_days')} дн. "
        "Не копится: новая награда продлевает до более позднего срока, а не складывается.\n\n"
        + ("\n".join(lines) or "Пока наград не было."), kb([back_row("god_cfg_vip")]))
