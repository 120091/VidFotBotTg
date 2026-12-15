"""GOD PANEL: NEXORA MIRROR — экземпляры ботов, переключение, заявки на зеркала."""
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from database import partners as P
from database.social import (
    instance_log,
    list_instances,
    list_mirror_submissions,
    review_mirror,
    set_instance_enabled,
)
from handlers.admin.base import audit, back_row, new_router
from handlers.common import esc, kb, safe_edit
from services import botpool

router = new_router()
STATE = {"active": "🟢", "paused": "⏸", "error": "⚠️", "deleted": "🗑"}


@router.callback_query(F.data == "god_mirrors")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await dashboard(callback.message, 0)


@router.callback_query(F.data.regexp(r"^god_mpage_\d+$"))
async def mirror_page(callback: CallbackQuery):
    await callback.answer()
    await dashboard(callback.message, int(callback.data.rsplit("_", 1)[1]))


async def dashboard(message, page=0):
    """Единый реестр всех зеркал, а не только заявок/инстансов основного бота."""
    bots = P.list_all_admin()
    total = len(bots)
    page_size = 8
    page = max(0, min(int(page), max(0, (total - 1) // page_size)))
    start = page * page_size
    entries = bots[start:start + page_size]
    rows = []
    lines = []
    for b in entries:
        bid = int(b["bot_id"])
        icon = STATE.get(b["status"], "▫️")
        group = "в архиве ✅" if b.get("in_group") else "нет в архиве ⚠️"
        lines.append(f"{icon} <b>@{esc(b.get('username') or bid)}</b> · {esc(b['status'])} · {group}\n"
                     f"   владелец: <code>{int(b['owner_id'])}</code> · ID: <code>{bid}</code>")
        rows.append([(f"⚙️ @{(b.get('username') or str(bid))[:25]} · {icon}", f"god_pb_{bid}")])
    if total > page_size:
        nav = []
        if page:
            nav.append(("◀️", f"god_mpage_{page - 1}", "primary"))
        nav.append((f"{page + 1}/{(total + page_size - 1) // page_size}", f"god_mpage_{page}", "success"))
        if start + page_size < total:
            nav.append(("▶️", f"god_mpage_{page + 1}", "primary"))
        rows.append(nav)
    pend = len(list_mirror_submissions("pending", 50))
    rows += [[("➕ Как добавить зеркало", "god_madd")],
             [(f"📥 Старые заявки ({pend})", "god_msub"), ("📊 Отчёт", "god_mrep")],
             [("📜 Журнал", "god_milog")], back_row()]
    instances = list_instances()
    online = sum(1 for i in instances if i["status"] == "online" and i["enabled"])
    text = ("🪞 <b>NEXORA MIRROR · реестр</b>\n\n"
            f"Зеркал пользователей: <b>{total}</b> · системных экземпляров: <b>{len(instances)}</b> "
            f"(онлайн: {online})\n"
            "Открой зеркало, чтобы увидеть владельца, доступ к архиву, состояние и действия.\n\n"
            + ("\n".join(lines) if lines else "Пока нет подключённых зеркал. Создай его через /mybots — оно появится здесь автоматически."))
    await safe_edit(message, text, kb(rows))


@router.callback_query(F.data == "god_madd")
async def mirror_add_help(callback: CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message,
                    "➕ <b>Добавление зеркала</b>\n\n"
                    "Безопасно добавляй бота через штатный раздел <code>/mybots</code> основного бота: "
                    "поддерживается создание управляемого зеркала и подключение своего бота. "
                    "После создания запись автоматически появится в этом реестре — здесь можно проверить "
                    "доступ к архиву, включить, остановить или удалить зеркало.\n\n"
                    "Чтобы открыть архив конкретному зеркалу: открой его карточку → «Добавить в архив», "
                    "добавь бота в основную группу хранилища и выдай права администратора.",
                    kb([[("⬅️ К реестру", "god_mirrors", "primary")]]))

@router.callback_query(F.data.regexp(r"^god_mi_\d+$"))
async def toggle(callback: CallbackQuery, state: FSMContext):
    bid = int(callback.data.rsplit("_", 1)[1])
    inst = next((i for i in list_instances() if i["bot_id"] == bid), None)
    if inst:
        set_instance_enabled(bid, not inst["enabled"])
        audit(callback, "instance_toggle", str(bid), "off" if inst["enabled"] else "on")
    await home(callback, state)


@router.callback_query(F.data == "god_mrep")
async def report(callback: CallbackQuery):
    """Сводка владельцу: что происходит на каждом зеркале и сколько они принесли."""
    await callback.answer()
    bots = P.list_all_admin()
    from database import paydb
    from database.db import get_admin_logs
    money = paydb.revenue_by_source()
    total_users = total_views = total_stars = 0
    lines = []
    for b in bots:
        st = P.stats(b["bot_id"])
        cash = money.get(int(b["bot_id"]), {"stars": 0, "payments": 0})
        total_users += st["users"]
        total_views += st["views"]
        total_stars += cash["stars"]
        lines.append(
            f"{STATE.get(b['status'], '▫️')} <b>@{esc(b['username'])}</b> · владелец <code>{b['owner_id']}</code>\n"
            f"   👥 {st['users']} · 👀 {st['views']} · ⭐ {cash['stars']} ({cash['payments']} оплат)\n"
            f"   📡 {b.get('last_poll') or '—'}" + (f" · ⚠️ {esc(b['last_error'])}" if b.get("last_error") else ""))
    active = sum(1 for b in bots if b["status"] == "active")
    bad = sum(1 for b in bots if b["status"] == "error")
    actions = [f"{r['created_at'][5:16]} · {esc(r['action'])} · {esc(str(r['target'] or ''))}"
               for r in get_admin_logs(8)
               if any(k in (r["action"] or "") for k in ("partner", "mirror", "instance", "pbot"))]
    text = ("📊 <b>Отчёт по зеркалам</b>\n\n"
            f"Всего: <b>{len(bots)}</b> · активных {active} · с ошибкой {bad}\n"
            f"Пользователей через зеркала: <b>{total_users}</b> · просмотров: <b>{total_views}</b>\n"
            f"Звёзд через зеркала: <b>{total_stars}</b> ⭐\n\n"
            + ("\n".join(lines) or "Зеркал нет.")
            + "\n\n🕓 <b>Последние действия</b>\n"
            + ("\n".join(actions) or "Действий не было."))
    await safe_edit(callback.message, text, kb([back_row("god_mirrors")]))


@router.callback_query(F.data == "god_milog")
async def log(callback: CallbackQuery):
    await callback.answer()
    lines = [f"{r['created_at'][5:16]} · @{esc(r['username'] or r['bot_id'])} · {r['event']}"
             for r in instance_log(15)]
    await safe_edit(callback.message, "📜 <b>Журнал экземпляров</b>\n\n" + ("\n".join(lines) or "Пусто."),
                    kb([back_row("god_mirrors")]))


@router.callback_query(F.data == "god_msub")
async def subs(callback: CallbackQuery):
    await callback.answer()
    items = list_mirror_submissions("pending", 8)
    rows = []
    text = ["📥 <b>Заявки на официальное зеркало</b>\n",
            "Проверь вручную, что бот настоящий и работает как зеркало (не фейк), и только потом одобряй. "
            "Бонус выдаётся один раз на пользователя.\n"]
    for s in items:
        text.append(f"#{s['id']} @{esc(s['bot_username'])} · от <code>{s['user_id']}</code>")
        rows.append([(f"✅ #{s['id']}", f"god_msr_y_{s['id']}"), (f"❌ #{s['id']}", f"god_msr_n_{s['id']}")])
    if not items:
        text.append("Новых заявок нет.")
    await safe_edit(callback.message, "\n".join(text), kb(rows + [back_row("god_mirrors")]))


@router.callback_query(F.data.regexp(r"^god_msr_[yn]_\d+$"))
async def review(callback: CallbackQuery):
    _, _, verdict, sid = callback.data.split("_")
    res = review_mirror(int(sid), callback.from_user.id, verdict == "y")
    if not res:
        await callback.answer("Уже обработана", show_alert=True)
    else:
        audit(callback, "mirror_review", sid, f"{'approve' if verdict == 'y' else 'reject'} reward={res['reward']}")
        await callback.answer("Готово")
        text = (f"🪞 Заявка на зеркало @{res['bot_username']} одобрена!"
                + (f" Бонус: +{res['reward']} NC." if res["reward"] else "")) if verdict == "y" \
            else f"🪞 Заявка на зеркало @{res['bot_username']} отклонена."
        try:
            await botpool.notify_user(res["user_id"], text)
        except Exception:
            pass
    await subs(callback)
