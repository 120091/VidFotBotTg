"""Ядро базы данных NEXORA: подключения, безопасные миграции, настройки,
единый леджер NC, VIP, блокировки, журнал действий администраторов.

Главные принципы:
* Ни одна миграция не удаляет данные: только CREATE IF NOT EXISTS и ADD COLUMN.
* Перед первой миграцией автоматически делается резервная копия.
* ВСЕ изменения баланса идут через `ledger_apply` внутри транзакции:
  баланс не может стать отрицательным, а операции с одинаковым (kind, ref)
  не выполняются повторно (защита от двойных начислений).
"""
import math
import shutil
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from database.pg_compat import connect as connect_db, is_remote, table_columns as db_table_columns

from config import (
    ADMIN_IDS,
    BACKUP_DIR,
    DB_NAME,
    NEXORA_DATABASE_URL,
    LEGACY_TASKS,
    PAY_DB_NAME,
    PAY_DATABASE_URL,
    PHOTO_PRICE,
    PHOTO_REWARD,
    REFERRAL_BONUS,
    START_BONUS,
    VIDEO_PRICE,
    VIDEO_REWARD,
)

DT_FMT = "%Y-%m-%d %H:%M:%S"
SCHEMA_VERSION = 3


# ==================================================
# ВРЕМЯ И ЧИСЛА
# ==================================================

def utcnow():
    """Текущее время UTC (naive). Вся база хранит время в UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now_str():
    return utcnow().strftime(DT_FMT)


def day_key():
    return utcnow().strftime("%Y-%m-%d")


def parse_dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    value = str(value).strip()
    for fmt in (DT_FMT, "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def scale(base, mult):
    """Округление «как в школе», результат не меньше 0."""
    try:
        return max(0, int(math.floor(float(base) * float(mult) + 0.5)))
    except (TypeError, ValueError):
        return 0


# ==================================================
# ПОДКЛЮЧЕНИЯ
# ==================================================

class InsufficientFunds(ValueError):
    pass


def get_connection():
    conn = connect_db(DB_NAME, url=NEXORA_DATABASE_URL, schema="nexora")
    if not is_remote(NEXORA_DATABASE_URL):
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def conn_ctx():
    """Соединение в режиме автокоммита (каждый запрос — отдельная транзакция)."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def tx():
    """Атомарная транзакция с немедленной блокировкой записи.

    Всё внутри либо применяется целиком, либо откатывается целиком.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
    finally:
        conn.close()


def table_columns(conn, table):
    return db_table_columns(conn, table)


def _add_col(conn, table, col, ddl):
    if col not in table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


# ==================================================
# НАСТРОЙКИ (редактируются в GOD PANEL)
# ==================================================

DEFAULT_SETTINGS = {
    # экономика
    "start_bonus": START_BONUS,
    "photo_price": PHOTO_PRICE,
    "video_price": VIDEO_PRICE,
    "photo_reward": PHOTO_REWARD,
    "video_reward": VIDEO_REWARD,
    "referral_bonus": REFERRAL_BONUS,
    # VIP
    "vip_price_stars": 300,
    "vip_days": 30,
    "vip_mult_content": 1.5,
    "vip_mult_referral": 1.5,
    "vip_mult_activity": 1.5,
    "vip_free_photos_day": 10,
    "vip_free_videos_day": 0,
    # VIP за топ авторов
    "top_vip_enabled": 1,
    "top_vip_period": "week",
    "top_vip_count": 2,
    "top_vip_days": 4,
    # администраторы
    "admins_free": 1,
    # рефералы
    "ref_daily_limit": 30,
    "ref_per_photos_n": 1000,
    "ref_per_photos_reward": 1,
    "ref_per_videos_n": 1000,
    "ref_per_videos_reward": 1,
    # зеркала
    "mirror_bonus": 50,
    "animated_emoji": 1,
    "emoji_sets": "tgiosicons,tgmacicons,adaptiveqp_by_emsetbot",
    # переключатели функций
    "view_enabled": 1,
    "upload_enabled": 1,
    "purchases_enabled": 1,
    "tasks_enabled": 1,
    "reports_enabled": 1,
    "feat_refs": 1,
    "feat_tops": 1,
    "feat_vip": 1,
    "feat_shop": 1,
    "feat_donate": 1,
    "feat_profile": 1,
    "feat_support": 1,
    "feat_promo": 1,
    "feat_mirrors": 1,
    "feat_lang": 1,
    "notify_purchases": 1,
    # XP и уровни (размер наград пользователю не показывается)
    "xp_view_photo": 2,
    "xp_view_video": 3,
    "xp_upload_photo": 10,
    "xp_upload_video": 15,
    "xp_task": 20,
    "xp_ref_active": 10,
    "xp_per_star": 5,
    # цели по друзьям
    "friend_active_views": 3,
    # топы: VIP за зрителей
    "top_vip_viewers": 1,
    "top_vip_viewers_count": 2,
    "top_vip_viewers_days": 4,
    # модерация
    "mod_chat_id": 0,
    "mod_chats": "",              # дополнительные группы-архивы: id через запятую
    "autoindex": 1,
    "partner_bonus": 2,
    "feat_partners": 1,
    "partner_pay_pct": 5,          # % от звёзд оплаты зеркала, которые владелец получает монетами (100 ⭐ → 5 NC)
    "feat_chat": 0,
    "dup_threshold": 45,
    "update_notice": "auto",
    "sale_pct": 0,
    "ui_modern": 1,
    "brand_name": "NEXORA",
    "banner_file_id": "",
    "partner_create_bonus": 20,
    "partner_active_nc": 0.5,
    "partner_daily_cap": 100,
    "feat_games": 1, "game_min_bet": 10, "game_max_bet": 500, "game_edge_pct": 6, "game_daily_loss_cap": 1000,
    "game_cooldown": 3, "game_max_payout": 5000,
    "game_dice_on": 1, "game_darts_on": 1, "game_hoops_on": 1, "game_goal_on": 1, "game_bowling_on": 1,
    "game_duel_on": 1, "game_slots_on": 1, "game_coin_on": 1, "game_cards_on": 1, "game_mines_on": 1,
    "feat_favs": 1, "feat_transfer": 0, "feat_notify": 1, "gift_min": 5, "gift_fee_pct": 10,
    "gift_daily_cap": 200, "gift_min_days": 3,
    "streak_enabled": 1, "streak_start_days": 3, "streak_base": 1, "streak_step": 1, "streak_cap": 10,
    "streak_m7": 10, "streak_m14": 20, "streak_m30": 50, "streak_m60": 100, "streak_m100": 200,
    "streak_notify": 1, "daily_summary": 1, "daily_summary_hour": 9, "feat_badges": 1,
    "daily_bonus": 2,
    "referred_bonus": 1,
    "feat_off_silent": 0,
    "backup_to_group": 1,
    # платежи
    "donation_min": 1,
    "donation_max": 100000,
    "nc_vip_bonus_hours": 5,       # VIP в подарок за любую покупку NC (скрытый бонус)
    "nc_custom_enabled": 1,        # своя сумма пополнения NC
    "vip_lifetime_stars": 6666,    # VIP «навсегда»: цена в звёздах
    "vip_lifetime_usd": 666,       # VIP «навсегда»: цена в USDT
    "crypto_enabled": 0,           # крипта (USDT) в Nexora Pay: 1 — включено
    "crypto_asset": "USDT",
    "crypto_usd_per_star": 0.02,   # сколько $ стоит 1 ⭐ для расчёта крипто-цен
    "crypto_bonus_pct": 10,        # бонус NC за оплату криптой, %
    "crypto_min_usd": 1,
    "crypto_max_usd": 2000,
    "auto_moderation": "off",   # off | accept (принимать всё) | reject (отклонять всё)
    "reject_notify": 0,         # 1 — писать автору, что материал отклонён
    "donation_nc_per_star": 1,     # монеты за ⭐, если донатят не по кнопке (своя сумма)
    # прочее
    "default_lang": "ru",
    "autobackup_hours": 24,
    "autobackup_keep": 14,
    "broadcast_rate": 20,
    "sticker_welcome": "",
    "sticker_reward": "",
    "sticker_purchase": "",
    "sticker_vip": "",
}

_settings_cache = {"t": 0.0, "data": {}}
_CACHE_TTL = 2.0


def _load_settings():
    now = time.monotonic()
    if now - _settings_cache["t"] > _CACHE_TTL:
        try:
            with conn_ctx() as conn:
                rows = conn.execute("SELECT key, value FROM admin_settings").fetchall()
            _settings_cache["data"] = {r["key"]: r["value"] for r in rows}
        except sqlite3.Error:
            _settings_cache["data"] = {}
        _settings_cache["t"] = now
    return _settings_cache["data"]


def _cast(value, default):
    if isinstance(default, bool):
        return str(value).lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        try:
            return int(float(value))
        except (ValueError, TypeError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (ValueError, TypeError):
            return default
    return str(value)


def get_setting(key, default=None):
    if default is None:
        default = DEFAULT_SETTINGS.get(key)
    data = _load_settings()
    if key not in data:
        return default
    return _cast(data[key], default)


def set_setting(key, value):
    with conn_ctx() as conn:
        conn.execute("""
            INSERT INTO admin_settings (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                           updated_at = CURRENT_TIMESTAMP
        """, (str(key), str(value)))
    _settings_cache["t"] = 0.0


def get_economy_settings():
    return {k: get_setting(k) for k in (
        "photo_price", "video_price", "photo_reward", "video_reward",
        "referral_bonus", "start_bonus")}


# ==================================================
# РЕЗЕРВНЫЕ КОПИИ
# ==================================================

def _backup_one(src, dst):
    if not src.exists():
        return None
    s = sqlite3.connect(str(src))
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    return dst


def backup_all(label="manual"):
    """Копирует локальные SQLite-базы. У облачной БД резервирование на стороне провайдера."""
    if is_remote(NEXORA_DATABASE_URL) or is_remote(PAY_DATABASE_URL):
        raise RuntimeError("Облачная PostgreSQL-база: настройте её резервирование в панели провайдера")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d_%H%M%S")
    out = []
    for path in (DB_NAME, PAY_DB_NAME):
        dst = BACKUP_DIR / f"{path.stem}_{stamp}_{label}.db"
        if _backup_one(path, dst):
            out.append(dst)
    return out


def prune_backups(keep=14):
    """Оставляет `keep` последних копий каждой базы (premigrate не удаляются)."""
    removed = 0
    for stem in (DB_NAME.stem, PAY_DB_NAME.stem):
        files = sorted(
            (p for p in BACKUP_DIR.glob(f"{stem}_*.db") if "premigrate" not in p.name),
            key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[max(1, int(keep)):]:
            try:
                old.unlink()
                removed += 1
            except OSError:
                pass
    return removed


# ==================================================
# ИНИЦИАЛИЗАЦИЯ И МИГРАЦИИ
# ==================================================

def _schema_version(conn):
    try:
        row = conn.execute(
            "SELECT value FROM schema_info WHERE key = 'schema_version'").fetchone()
        return int(row["value"]) if row else 0
    except (sqlite3.Error, ValueError):
        return 0


def _init_db_unlocked():
    """Создаёт и безопасно обновляет схему. Вызывается под advisory lock на PostgreSQL."""
    if not is_remote(NEXORA_DATABASE_URL):
        DB_NAME.parent.mkdir(parents=True, exist_ok=True)
    existed = (not is_remote(NEXORA_DATABASE_URL) and DB_NAME.exists() and DB_NAME.stat().st_size > 0)

    with conn_ctx() as conn:
        if not is_remote(NEXORA_DATABASE_URL):
            conn.execute("PRAGMA journal_mode = WAL")
        version = _schema_version(conn)

    if existed and version < SCHEMA_VERSION:
        try:
            backup_all("premigrate")
        except Exception as error:      # копия — страховка, но не повод падать
            print(f"[NEXORA] Не удалось сделать копию перед миграцией: {error}")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _migrate(conn)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    _settings_cache["t"] = 0.0
    with conn_ctx() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS extra_admins (
            user_id INTEGER PRIMARY KEY, added_by INTEGER, added_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS user_titles (
            user_id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
            set_by INTEGER, set_at TEXT)""")
    load_extra_admins()
    from database.economy_ext import ensure_schema as _ext_schema
    _ext_schema()
    print(f"Nexora DB initialized: {DB_NAME}")


def init_db():
    """Initialize/migrate once safely even if Vercel starts several cold instances."""
    if not is_remote(NEXORA_DATABASE_URL):
        return _init_db_unlocked()
    lock_id = 614329806142
    lock_conn = get_connection()
    try:
        lock_conn.execute("SELECT pg_advisory_lock(?)", (lock_id,))
        try:
            return _init_db_unlocked()
        finally:
            lock_conn.execute("SELECT pg_advisory_unlock(?)", (lock_id,))
    finally:
        lock_conn.close()


def load_extra_admins():
    """Админы, назначенные владельцем, добавляются в общий набор ADMIN_IDS."""
    with conn_ctx() as c:
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM extra_admins")]
    ADMIN_IDS.update(ids)
    return ids


def list_extra_admins():
    with conn_ctx() as c:
        return [dict(r) for r in c.execute("SELECT * FROM extra_admins ORDER BY added_at")]


def add_extra_admin(user_id, added_by):
    with conn_ctx() as c:
        c.execute("INSERT OR IGNORE INTO extra_admins (user_id, added_by, added_at) VALUES (?,?,?)",
                  (int(user_id), int(added_by), now_str()))
    ADMIN_IDS.add(int(user_id))


def remove_extra_admin(user_id):
    from config import OWNER_IDS
    if int(user_id) in OWNER_IDS:
        return False
    with conn_ctx() as c:
        c.execute("DELETE FROM extra_admins WHERE user_id = ?", (int(user_id),))
    ADMIN_IDS.discard(int(user_id))
    return True


def _once(conn, key):
    """True, если шаг миграции с таким ключом ещё не выполнялся (и помечает его)."""
    if conn.execute("SELECT 1 FROM schema_info WHERE key = ?", (key,)).fetchone():
        return False
    conn.execute("INSERT INTO schema_info (key, value) VALUES (?, ?)", (key, now_str()))
    return True


def _migrate(conn):
    c = conn.execute

    c("""CREATE TABLE IF NOT EXISTS schema_info (key TEXT PRIMARY KEY, value TEXT)""")

    # ---------- пользователи ----------
    c("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        coins INTEGER NOT NULL DEFAULT 0,
        upload_mode INTEGER NOT NULL DEFAULT 0)""")
    cols = table_columns(conn, "users")
    if "coins" not in cols:
        c("ALTER TABLE users ADD COLUMN coins INTEGER NOT NULL DEFAULT 0")
        if "balance" in cols:
            c("UPDATE users SET coins = COALESCE(balance, 0)")
    for col, ddl in (
        ("upload_mode", "INTEGER NOT NULL DEFAULT 0"),
        ("username", "TEXT"),
        ("first_name", "TEXT"),
        ("lang", "TEXT"),
        ("registered_at", "TEXT"),
        ("last_seen", "TEXT"),
        ("last_bot_id", "INTEGER"),
        ("origin_bot_id", "INTEGER"),
        ("vip_until", "TEXT"),
        ("vip_award_until", "TEXT"),
        ("photos_viewed", "INTEGER NOT NULL DEFAULT 0"),
        ("videos_viewed", "INTEGER NOT NULL DEFAULT 0"),
        ("bot_blocked", "INTEGER NOT NULL DEFAULT 0"),
        ("menu_ver", "TEXT"),
    ):
        _add_col(conn, "users", col, ddl)
    c("UPDATE users SET menu_ver='0' WHERE menu_ver IS NULL")
    c("CREATE INDEX IF NOT EXISTS idx_users_username ON users(LOWER(username))")

    # ---------- контент ----------
    c("""CREATE TABLE IF NOT EXISTS content (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_id TEXT NOT NULL, file_type TEXT NOT NULL,
        owner_id INTEGER, status TEXT DEFAULT 'approved')""")
    for col, ddl in (
        ("owner_id", "INTEGER"),
        ("status", "TEXT DEFAULT 'approved'"),
        ("file_unique_id", "TEXT"),
        ("file_bot_id", "INTEGER"),
        ("created_at", "TEXT"),
        ("approved_at", "TEXT"),
        ("moderated_by", "INTEGER"),
        ("reject_reason", "TEXT"),
        ("storage_chat_id", "INTEGER"),
        ("storage_message_id", "INTEGER"),
        ("mod_chat_id", "INTEGER"),
        ("mod_message_id", "INTEGER"),
        ("file_size", "INTEGER"), ("width", "INTEGER"), ("height", "INTEGER"),
        ("duration", "INTEGER"), ("phash", "TEXT"), ("dup_note", "TEXT"), ("dup_of", "INTEGER"),
    ):
        _add_col(conn, "content", col, ddl)
    c("CREATE INDEX IF NOT EXISTS idx_content_owner ON content(owner_id)")
    c("CREATE INDEX IF NOT EXISTS idx_content_status ON content(status, file_type)")
    c("CREATE INDEX IF NOT EXISTS idx_content_uid ON content(file_unique_id)")

    c("""CREATE TABLE IF NOT EXISTS upload_drafts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        file_id TEXT NOT NULL, file_type TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    _add_col(conn, "upload_drafts", "file_unique_id", "TEXT")
    _add_col(conn, "upload_drafts", "bot_id", "INTEGER")
    for _c, _d in (("file_size", "INTEGER"), ("width", "INTEGER"), ("height", "INTEGER"),
                   ("duration", "INTEGER"), ("phash", "TEXT")):
        _add_col(conn, "upload_drafts", _c, _d)
    c("CREATE INDEX IF NOT EXISTS idx_upload_drafts_user ON upload_drafts(user_id, id)")

    c("""CREATE TABLE IF NOT EXISTS content_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT, content_id INTEGER NOT NULL,
        reporter_id INTEGER NOT NULL, reason TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'open',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (content_id, reporter_id))""")

    # ---------- просмотры ----------
    c("""CREATE TABLE IF NOT EXISTS watch_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        file_type TEXT NOT NULL, content_id INTEGER NOT NULL,
        viewed_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE INDEX IF NOT EXISTS idx_watch_history_user_type
         ON watch_history(user_id, file_type, id)""")
    c("""CREATE TABLE IF NOT EXISTS views_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        content_id INTEGER NOT NULL, file_type TEXT NOT NULL,
        paid INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL DEFAULT 'paid',
        created_at TEXT, day TEXT,
        delivered INTEGER NOT NULL DEFAULT 0, delivered_at TEXT,
        refunded INTEGER NOT NULL DEFAULT 0)""")
    c("CREATE INDEX IF NOT EXISTS idx_views_user ON views_log(user_id, delivered_at)")
    c("CREATE INDEX IF NOT EXISTS idx_views_pending ON views_log(delivered, refunded, created_at)")
    c("""CREATE TABLE IF NOT EXISTS free_views (
        user_id INTEGER NOT NULL, day TEXT NOT NULL,
        photos INTEGER NOT NULL DEFAULT 0, videos INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, day))""")

    # ---------- леджер NC ----------
    c("""CREATE TABLE IF NOT EXISTS economy_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        amount INTEGER NOT NULL, balance_after INTEGER NOT NULL,
        reason TEXT DEFAULT '', admin_id INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    _add_col(conn, "economy_transactions", "kind", "TEXT")
    _add_col(conn, "economy_transactions", "ref", "TEXT")
    c("CREATE INDEX IF NOT EXISTS idx_economy_user ON economy_transactions(user_id, id)")
    c("""CREATE UNIQUE INDEX IF NOT EXISTS idx_economy_kind_ref
         ON economy_transactions(kind, ref) WHERE ref IS NOT NULL""")

    # ---------- настройки, блокировки, журнал ----------
    c("""CREATE TABLE IF NOT EXISTS admin_settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE TABLE IF NOT EXISTS blocked_users (
        user_id INTEGER PRIMARY KEY, reason TEXT DEFAULT '', blocked_by INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE TABLE IF NOT EXISTS admin_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL,
        action TEXT NOT NULL, details TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    _add_col(conn, "admin_logs", "target", "TEXT DEFAULT ''")
    _add_col(conn, "admin_logs", "result", "TEXT DEFAULT 'ok'")

    # ---------- VIP ----------
    c("""CREATE TABLE IF NOT EXISTS vip_grants (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        days INTEGER NOT NULL, source TEXT NOT NULL, ref TEXT, admin_id INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE UNIQUE INDEX IF NOT EXISTS idx_vip_source_ref
         ON vip_grants(source, ref) WHERE ref IS NOT NULL""")
    c("""CREATE TABLE IF NOT EXISTS weekly_awards (
        id INTEGER PRIMARY KEY AUTOINCREMENT, period_key TEXT NOT NULL,
        user_id INTEGER NOT NULL, rank INTEGER NOT NULL, days INTEGER NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (period_key, user_id))""")

    # ---------- рефералы и события ----------
    c("""CREATE TABLE IF NOT EXISTS referrals (
        referred_id INTEGER PRIMARY KEY, referrer_id INTEGER NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    for col, ddl in (
        ("reg_reward", "INTEGER NOT NULL DEFAULT 0"),
        ("activity_reward", "INTEGER NOT NULL DEFAULT 0"),
        ("event_id", "INTEGER"),
        ("photo_blocks", "INTEGER NOT NULL DEFAULT 0"),
        ("video_blocks", "INTEGER NOT NULL DEFAULT 0"),
    ):
        _add_col(conn, "referrals", col, ddl)
    c("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id, created_at)")
    c("""CREATE TABLE IF NOT EXISTS referral_milestones (
        id INTEGER PRIMARY KEY AUTOINCREMENT, photos INTEGER NOT NULL DEFAULT 0,
        videos INTEGER NOT NULL DEFAULT 0, reward INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1)""")
    c("""CREATE TABLE IF NOT EXISTS referral_awards (
        id INTEGER PRIMARY KEY AUTOINCREMENT, referred_id INTEGER NOT NULL,
        referrer_id INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0, event_id INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (referred_id, kind, key))""")
    c("""CREATE TABLE IF NOT EXISTS nexora_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
        referral_multiplier REAL DEFAULT 1, active INTEGER DEFAULT 1,
        starts_at TEXT, ends_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    _add_col(conn, "nexora_events", "description", "TEXT DEFAULT ''")

    # ---------- задания ----------
    c("""CREATE TABLE IF NOT EXISTS dynamic_tasks (
        task_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
        chat_id INTEGER NOT NULL DEFAULT 0, reward INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    for col, ddl in (
        ("task_type", "TEXT NOT NULL DEFAULT 'channel'"),
        ("chat_ref", "TEXT DEFAULT ''"),
        ("description", "TEXT DEFAULT ''"),
        ("check_mode", "TEXT NOT NULL DEFAULT 'member'"),
        ("max_completions", "INTEGER NOT NULL DEFAULT 0"),
        ("invite_link", "TEXT"),
    ):
        _add_col(conn, "dynamic_tasks", col, ddl)
    c("""CREATE TABLE IF NOT EXISTS task_join_requests (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (chat_id, user_id))""")
    c("""CREATE TABLE IF NOT EXISTS task_invites (
        user_id INTEGER NOT NULL, task_id INTEGER NOT NULL, invite_link TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, task_id))""")
    c("""CREATE TABLE IF NOT EXISTS task_completions (
        user_id INTEGER NOT NULL, task_id INTEGER NOT NULL, reward INTEGER NOT NULL,
        completed_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, task_id))""")
    c("""CREATE TABLE IF NOT EXISTS task_submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'collecting',
        created_at TEXT, reviewed_by INTEGER, reviewed_at TEXT, note TEXT DEFAULT '')""")
    c("CREATE INDEX IF NOT EXISTS idx_subs_status ON task_submissions(status, id)")
    c("""CREATE TABLE IF NOT EXISTS task_submission_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT, submission_id INTEGER NOT NULL,
        file_id TEXT NOT NULL, file_type TEXT NOT NULL)""")

    # ---------- поддержка ----------
    c("""CREATE TABLE IF NOT EXISTS support_tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        category TEXT DEFAULT 'other', status TEXT NOT NULL DEFAULT 'new',
        subject TEXT DEFAULT '', created_at TEXT, updated_at TEXT)""")
    c("""CREATE TABLE IF NOT EXISTS support_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL,
        sender TEXT NOT NULL, admin_id INTEGER, text TEXT DEFAULT '',
        media_type TEXT, file_id TEXT, created_at TEXT)""")
    c("CREATE INDEX IF NOT EXISTS idx_support_msgs ON support_messages(ticket_id, id)")

    # ---------- промокоды ----------
    c("""CREATE TABLE IF NOT EXISTS promocodes (
        code TEXT PRIMARY KEY, reward_nc INTEGER NOT NULL DEFAULT 0,
        vip_days INTEGER NOT NULL DEFAULT 0, max_uses INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT, active INTEGER NOT NULL DEFAULT 1, created_by INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE TABLE IF NOT EXISTS promo_uses (
        code TEXT NOT NULL, user_id INTEGER NOT NULL,
        used_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (code, user_id))""")

    # ---------- рассылки ----------
    c("""CREATE TABLE IF NOT EXISTS broadcasts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'running', total INTEGER DEFAULT 0,
        sent INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0,
        src_chat_id INTEGER, src_message_id INTEGER,
        button_text TEXT, button_url TEXT, created_at TEXT, finished_at TEXT)""")

    # ---------- зеркала ----------
    c("""CREATE TABLE IF NOT EXISTS bot_instances (
        bot_id INTEGER PRIMARY KEY, username TEXT, role TEXT DEFAULT 'mirror',
        status TEXT DEFAULT 'online', last_heartbeat TEXT, last_error TEXT DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1)""")
    c("""CREATE TABLE IF NOT EXISTS instance_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id INTEGER, event TEXT,
        details TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c("""CREATE TABLE IF NOT EXISTS mirror_submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        bot_username TEXT NOT NULL, note TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending', reward INTEGER NOT NULL DEFAULT 0,
        reviewed_by INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    # ---------- магазин ----------
    c("""CREATE TABLE IF NOT EXISTS nc_packages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nc INTEGER NOT NULL,
        stars INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0)""")
    c("""CREATE TABLE IF NOT EXISTS support_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        amount INTEGER NOT NULL, currency TEXT NOT NULL,
        charge_id TEXT UNIQUE NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    # ================= одноразовые шаги с данными =================
    if _once(conn, "seed_legacy_tasks"):
        for task_id, task in LEGACY_TASKS.items():
            if not conn.execute("SELECT 1 FROM dynamic_tasks WHERE task_id = ?",
                                (int(task_id),)).fetchone():
                c("""INSERT INTO dynamic_tasks
                     (task_id, title, task_type, chat_id, reward, check_mode, active)
                     VALUES (?, ?, 'channel', ?, ?, 'member', 1)""",
                  (int(task_id), str(task["title"]), int(task["chat_id"]),
                   int(task["reward"])))
        # Новые задания не должны получить номер, под которым уже есть выполнения.
        top = conn.execute("""
            SELECT MAX(m) AS m FROM (
                SELECT COALESCE(MAX(task_id), 0) AS m FROM task_completions
                UNION ALL SELECT COALESCE(MAX(task_id), 0) FROM task_invites
                UNION ALL SELECT COALESCE(MAX(task_id), 0) FROM dynamic_tasks)""").fetchone()["m"] or 0
        if is_remote(NEXORA_DATABASE_URL):
            conn.execute("SELECT setval(pg_get_serial_sequence('dynamic_tasks', 'task_id'), GREATEST(1, ?), true)",
                         (int(top),))
        elif conn.execute("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'dynamic_tasks'",
                          (int(top),)).rowcount == 0:
            c("INSERT INTO sqlite_sequence (name, seq) VALUES ('dynamic_tasks', ?)", (int(top),))
        # Старая версия писала в эту таблицу перепутанные значения: чистим только их.
        c("DELETE FROM task_join_requests WHERE chat_id > 0")

    if _once(conn, "backfill_content"):
        from config import PRIMARY_BOT_ID
        c("UPDATE content SET file_bot_id = ? WHERE file_bot_id IS NULL", (PRIMARY_BOT_ID or None,))

    if _once(conn, "backfill_views"):
        # Реальные просмотры, которые ещё есть в истории (она хранит последние 20).
        c("""UPDATE users SET photos_viewed = (SELECT COUNT(*) FROM watch_history w
               WHERE w.user_id = users.user_id AND w.file_type = 'photo')""")
        c("""UPDATE users SET videos_viewed = (SELECT COUNT(*) FROM watch_history w
               WHERE w.user_id = users.user_id AND w.file_type = 'video')""")

    if _once(conn, "seed_milestones"):
        if not conn.execute("SELECT 1 FROM referral_milestones").fetchone():
            c("INSERT INTO referral_milestones (photos, videos, reward) VALUES (3, 3, 3)")
            c("INSERT INTO referral_milestones (photos, videos, reward) VALUES (10, 10, 5)")

    if _once(conn, "baseline_referrals"):
        # Уже существующие рефералы не получают награды «задним числом».
        for ref in conn.execute("""
                SELECT r.referred_id, r.referrer_id, u.photos_viewed AS p, u.videos_viewed AS v
                FROM referrals r LEFT JOIN users u ON u.user_id = r.referred_id""").fetchall():
            p, v = int(ref["p"] or 0), int(ref["v"] or 0)
            for m in conn.execute("SELECT * FROM referral_milestones").fetchall():
                if p >= m["photos"] and v >= m["videos"]:
                    c("""INSERT OR IGNORE INTO referral_awards
                         (referred_id, referrer_id, kind, key, amount)
                         VALUES (?, ?, 'milestone', ?, 0)""",
                      (ref["referred_id"], ref["referrer_id"], f"m{m['id']}"))
            n_p = int(DEFAULT_SETTINGS["ref_per_photos_n"])
            n_v = int(DEFAULT_SETTINGS["ref_per_videos_n"])
            c("UPDATE referrals SET photo_blocks = ?, video_blocks = ? WHERE referred_id = ?",
              (p // n_p, v // n_v, ref["referred_id"]))

    c("""CREATE TABLE IF NOT EXISTS donation_presets (
         id INTEGER PRIMARY KEY AUTOINCREMENT, stars INTEGER NOT NULL UNIQUE,
         nc INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1, sort_order INTEGER DEFAULT 0)""")
    if _once(conn, "seed_donation_presets"):
        if not conn.execute("SELECT 1 FROM donation_presets").fetchone():
            # монеты за донат меньше, чем за покупку (1⭐ ≈ 2.5 NC): покупка выгоднее, донат — поддержка с бонусом
            for i, (stars, nc) in enumerate(((10, 10), (50, 55), (100, 120), (500, 650))):
                c("INSERT INTO donation_presets (stars, nc, active, sort_order) VALUES (?, ?, 1, ?)",
                  (stars, nc, i))

    if _once(conn, "seed_packages"):
        if not conn.execute("SELECT 1 FROM nc_packages").fetchone():
            # курс по умолчанию: 100 NC = 40 ⭐ (меняется в админ-панели, в пакетах)
            for i, (nc, stars) in enumerate(((100, 40), (250, 100), (600, 240), (1500, 600))):
                c("INSERT INTO nc_packages (nc, stars, sort_order) VALUES (?, ?, ?)",
                  (nc, stars, i))

    c("""INSERT INTO schema_info (key, value) VALUES ('schema_version', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
      (str(SCHEMA_VERSION),))


# ==================================================
# ПОЛЬЗОВАТЕЛИ
# ==================================================

SUPPORTED_LANGS = ("ru", "en", "es", "pt", "de", "tr", "ja")
_LANG_MAP = {"uk": "ru", "be": "ru", "kk": "ru", "uz": "ru", "ky": "ru", "tg": "ru",
             "az": "tr"}


def guess_lang(language_code):
    code = (language_code or "").lower().split("-")[0]
    code = _LANG_MAP.get(code, code)
    return code if code in SUPPORTED_LANGS else "en"


def _cur_version():
    from services.version import VERSION
    return VERSION


def create_user(user_id, username=None, first_name=None, lang=None, bot_id=None):
    """Создаёт пользователя (со стартовым бонусом) или обновляет профиль.

    Возвращает True, если пользователь создан только что.
    """
    user_id = int(user_id)
    with tx() as conn:
        now = now_str()
        cur = conn.execute("""
            INSERT OR IGNORE INTO users
            (user_id, coins, upload_mode, username, first_name, lang,
             registered_at, last_seen, last_bot_id, menu_ver)
            VALUES (?, 0, 0, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, username, first_name, lang, now, now, bot_id, _cur_version()))
        created = cur.rowcount == 1
        if created:
            conn.execute("UPDATE users SET origin_bot_id = ? WHERE user_id = ?", (bot_id, user_id))
            if bot_id:
                pb = conn.execute("SELECT owner_id FROM partner_bots WHERE bot_id = ? AND status = 'active'",
                                  (bot_id,)).fetchone()
                share = max(0, int(get_setting("partner_bonus") or 0))
                if pb and share and int(pb["owner_id"]) != user_id:
                    ledger_apply(conn, int(pb["owner_id"]), share, "Новый пользователь в твоём боте",
                                 "partner_bonus", ref=f"pb:{bot_id}:{user_id}")
            bonus = max(0, int(get_setting("start_bonus")))
            if bonus:
                ledger_apply(conn, user_id, bonus, "Бонус за регистрацию", "start",
                             ref=f"start:{user_id}")
        else:
            conn.execute("""
                UPDATE users SET
                  username = COALESCE(?, username),
                  first_name = COALESCE(?, first_name),
                  last_seen = ?,
                  last_bot_id = COALESCE(?, last_bot_id)
                WHERE user_id = ?
            """, (username, first_name, now, bot_id, user_id))
        return created


def touch_user(user_id, username=None, first_name=None, bot_id=None):
    """Лёгкое обновление профиля при каждом действии. False — пользователя нет."""
    with conn_ctx() as conn:
        return conn.execute("""
            UPDATE users SET username = ?, first_name = COALESCE(?, first_name),
                   last_seen = ?, last_bot_id = COALESCE(?, last_bot_id), bot_blocked = 0
            WHERE user_id = ?
        """, (username, first_name, now_str(), bot_id, int(user_id))).rowcount > 0


def user_exists(user_id):
    with conn_ctx() as conn:
        return conn.execute("SELECT 1 FROM users WHERE user_id = ?",
                            (int(user_id),)).fetchone() is not None


def get_user(user_id):
    with conn_ctx() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?",
                           (int(user_id),)).fetchone()
        return dict(row) if row else None


def find_user(query):
    """Поиск по Telegram ID или username (с @ или без)."""
    q = (query or "").strip()
    if not q:
        return None
    with conn_ctx() as conn:
        if q.lstrip("-").isdigit():
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (int(q),)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM users WHERE LOWER(username) = LOWER(?)",
                (q.lstrip("@"),)).fetchone()
        return dict(row) if row else None


def set_lang(user_id, lang):
    if lang not in SUPPORTED_LANGS:
        return False
    with conn_ctx() as conn:
        conn.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, int(user_id)))
    return True


def mark_bot_blocked(user_id, flag=True):
    with conn_ctx() as conn:
        conn.execute("UPDATE users SET bot_blocked = ? WHERE user_id = ?",
                     (int(bool(flag)), int(user_id)))


def display_name(user):
    """Публичное имя для рейтингов: без Telegram ID и приватных данных."""
    if user:
        name = (user.get("first_name") or "").strip()
        if name:
            return name[:24]
        if user.get("username"):
            return "@" + user["username"][:24]
    return "Участник"


def get_balance(user_id):
    with conn_ctx() as conn:
        row = conn.execute("SELECT coins FROM users WHERE user_id = ?",
                           (int(user_id),)).fetchone()
        return int(row["coins"] or 0) if row else 0


# ==================================================
# ЛЕДЖЕР NC — ЕДИНСТВЕННОЕ МЕСТО ИЗМЕНЕНИЯ БАЛАНСА
# ==================================================

def ledger_apply(conn, user_id, amount, reason, kind, ref=None, admin_id=None):
    """Изменяет баланс внутри уже открытой транзакции `tx()`.

    * kind + ref уникальны: повторная операция возвращает None и ничего не меняет;
    * баланс не может уйти в минус (InsufficientFunds).
    Возвращает новый баланс.
    """
    user_id, amount = int(user_id), int(amount)
    if ref is not None:
        ref = str(ref)
        if conn.execute("SELECT 1 FROM economy_transactions WHERE kind = ? AND ref = ?",
                        (kind, ref)).fetchone():
            return None
    balance_sql = "SELECT coins FROM users WHERE user_id = ?"
    if is_remote(NEXORA_DATABASE_URL):
        # SQLite BEGIN IMMEDIATE serializes writers; PostgreSQL needs a row lock
        # to prevent concurrent credits/debits from overwriting each other.
        balance_sql += " FOR UPDATE"
    row = conn.execute(balance_sql, (user_id,)).fetchone()
    if not row:
        raise ValueError(f"Пользователь {user_id} не найден")
    new_balance = int(row["coins"] or 0) + amount
    if new_balance < 0:
        raise InsufficientFunds("Недостаточно NC")
    conn.execute("UPDATE users SET coins = ? WHERE user_id = ?", (new_balance, user_id))
    conn.execute("""
        INSERT INTO economy_transactions
        (user_id, amount, balance_after, reason, admin_id, kind, ref, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (user_id, amount, new_balance, str(reason)[:300],
          int(admin_id) if admin_id is not None else None, kind, ref, now_str()))
    return new_balance


def change_coins(user_id, amount, reason="Изменение баланса", admin_id=None,
                 kind="admin", ref=None):
    """Отдельная операция с балансом. Бросает InsufficientFunds при нехватке."""
    user_id = int(user_id)
    if not user_exists(user_id):
        create_user(user_id)
    with tx() as conn:
        return ledger_apply(conn, user_id, int(amount), reason, kind, ref=ref,
                            admin_id=admin_id)


def get_economy_history(user_id, limit=20, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT * FROM economy_transactions WHERE user_id = ?
            ORDER BY id DESC LIMIT ? OFFSET ?""", (int(user_id), int(limit), int(offset)))]


def get_total_coins():
    with conn_ctx() as conn:
        return int(conn.execute(
            "SELECT COALESCE(SUM(coins), 0) AS t FROM users").fetchone()["t"])


def finance_journal(kind=None, limit=15, offset=0):
    """Общий журнал финансовых операций для GOD PANEL."""
    q = "SELECT * FROM economy_transactions"
    params = []
    if kind == "in":
        q += " WHERE amount > 0"
    elif kind == "out":
        q += " WHERE amount < 0"
    elif kind:
        q += " WHERE kind = ?"
        params.append(kind)
    q += " ORDER BY id DESC LIMIT ? OFFSET ?"
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(q, (*params, int(limit), int(offset)))]


def ledger_totals():
    with conn_ctx() as conn:
        r = conn.execute("""
            SELECT COALESCE(SUM(CASE WHEN amount > 0 THEN amount END), 0) AS issued,
                   COALESCE(SUM(CASE WHEN amount < 0 THEN -amount END), 0) AS spent
            FROM economy_transactions""").fetchone()
        return {"issued": int(r["issued"]), "spent": int(r["spent"])}


# ==================================================
# VIP
# ==================================================

def vip_info(user_id):
    u = get_user(user_id) or {}
    now = utcnow()
    paid = parse_dt(u.get("vip_until"))
    award = parse_dt(u.get("vip_award_until"))
    paid = paid if paid and paid > now else None
    award = award if award and award > now else None
    until = max([d for d in (paid, award) if d], default=None)
    return {"active": until is not None, "until": until,
            "paid_until": paid, "award_until": award}


def is_vip(user_id):
    return vip_info(user_id)["active"]


def vip_multipliers(user_id):
    """(множитель наград за контент, за рефералов, за активность приглашённых)."""
    if not is_vip(user_id):
        return 1.0, 1.0, 1.0
    return (max(1.0, float(get_setting("vip_mult_content"))),
            max(1.0, float(get_setting("vip_mult_referral"))),
            max(1.0, float(get_setting("vip_mult_activity"))))


def vip_grant_conn(conn, user_id, days, source, ref=None, admin_id=None):
    """Продлевает оплаченный VIP на `days` дней. Идемпотентно по (source, ref).

    Возвращает новую дату окончания (datetime) или None, если уже выдавалось.
    """
    days = int(days)
    if days <= 0:
        return None
    if ref is not None:
        cur = conn.execute("""
            INSERT OR IGNORE INTO vip_grants (user_id, days, source, ref, admin_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
                           (int(user_id), days, source, str(ref), admin_id, now_str()))
        if cur.rowcount != 1:
            return None
    else:
        conn.execute("""
            INSERT INTO vip_grants (user_id, days, source, admin_id, created_at)
            VALUES (?, ?, ?, ?, ?)""", (int(user_id), days, source, admin_id, now_str()))
    row = conn.execute("SELECT vip_until FROM users WHERE user_id = ?",
                       (int(user_id),)).fetchone()
    if not row:
        raise ValueError("Пользователь не найден")
    now = utcnow()
    current = parse_dt(row["vip_until"])
    base = current if current and current > now else now
    new = base + timedelta(days=days)
    conn.execute("UPDATE users SET vip_until = ? WHERE user_id = ?",
                 (new.strftime(DT_FMT), int(user_id)))
    return new


def vip_grant(user_id, days, source="admin", admin_id=None):
    if not user_exists(user_id):
        create_user(user_id)
    with tx() as conn:
        return vip_grant_conn(conn, user_id, days, source, admin_id=admin_id)


def vip_revoke(user_id, ref_source="admin"):
    """Снимает VIP полностью (оплаченный и выданный за топ)."""
    with conn_ctx() as conn:
        return conn.execute("""
            UPDATE users SET vip_until = NULL, vip_award_until = NULL
            WHERE user_id = ?""", (int(user_id),)).rowcount > 0


def vip_remove_days(user_id, days):
    """Убирает дни VIP (для отмены покупки при возврате Stars)."""
    with tx() as conn:
        row = conn.execute("SELECT vip_until FROM users WHERE user_id = ?",
                           (int(user_id),)).fetchone()
        cur = parse_dt(row["vip_until"]) if row else None
        if not cur:
            return None
        new = cur - timedelta(days=int(days))
        conn.execute("UPDATE users SET vip_until = ? WHERE user_id = ?",
                     (new.strftime(DT_FMT) if new > utcnow() else None, int(user_id)))
        return new


# ==================================================
# БЛОКИРОВКИ
# ==================================================

def block_user(user_id, admin_id, reason="Блокировка администратором"):
    user_id = int(user_id)
    if user_id in ADMIN_IDS:
        return False
    with conn_ctx() as conn:
        conn.execute("""
            INSERT INTO blocked_users (user_id, reason, blocked_by, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET reason = excluded.reason,
                blocked_by = excluded.blocked_by, created_at = excluded.created_at
        """, (user_id, str(reason)[:200], int(admin_id), now_str()))
    return True


def unblock_user(user_id, admin_id=None):
    with conn_ctx() as conn:
        return conn.execute("DELETE FROM blocked_users WHERE user_id = ?",
                            (int(user_id),)).rowcount > 0


def is_user_blocked(user_id):
    if int(user_id) in ADMIN_IDS:
        return False
    with conn_ctx() as conn:
        return conn.execute("SELECT 1 FROM blocked_users WHERE user_id = ?",
                            (int(user_id),)).fetchone() is not None


def get_block_info(user_id):
    with conn_ctx() as conn:
        row = conn.execute("SELECT * FROM blocked_users WHERE user_id = ?",
                           (int(user_id),)).fetchone()
        return dict(row) if row else None


def get_blocked_users(limit=30, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT b.*, u.username, u.first_name FROM blocked_users b
            LEFT JOIN users u ON u.user_id = b.user_id
            ORDER BY b.created_at DESC LIMIT ? OFFSET ?""", (int(limit), int(offset)))]


# ==================================================
# АУДИТ-ЖУРНАЛ АДМИНИСТРАТОРОВ
# ==================================================

def add_admin_log(admin_id, action, details="", target="", result="ok"):
    with conn_ctx() as conn:
        conn.execute("""
            INSERT INTO admin_logs (admin_id, action, details, target, result, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
                     (int(admin_id), str(action)[:100], str(details)[:500],
                      str(target)[:100], str(result)[:100], now_str()))


def get_user_title(user_id):
    """Личное звание, которое выдал владелец (пустое — нет звания)."""
    with conn_ctx() as c:
        row = c.execute("SELECT title FROM user_titles WHERE user_id = ?", (int(user_id),)).fetchone()
        return (row["title"] or "") if row else ""


def set_user_title(user_id, title, by=None):
    """Выдать, изменить или убрать (пустая строка) звание пользователя."""
    text = (title or "").strip()[:32]
    if text in ("-", "—"):
        text = ""
    with conn_ctx() as c:
        if not text:
            c.execute("DELETE FROM user_titles WHERE user_id = ?", (int(user_id),))
            return ""
        c.execute("""INSERT INTO user_titles (user_id, title, set_by, set_at) VALUES (?, ?, ?, ?)
                     ON CONFLICT(user_id) DO UPDATE SET title = excluded.title,
                     set_by = excluded.set_by, set_at = excluded.set_at""",
                  (int(user_id), text, int(by) if by else None, now_str()))
    return text


def get_admin_logs(limit=20, offset=0):
    with conn_ctx() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM admin_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (int(limit), int(offset)))]


# ==================================================
# РЕЖИМ ЗАГРУЗКИ
# ==================================================

def set_upload_mode(user_id, value):
    with conn_ctx() as conn:
        conn.execute("UPDATE users SET upload_mode = ? WHERE user_id = ?",
                     (int(value), int(user_id)))


def get_upload_mode(user_id):
    with conn_ctx() as conn:
        row = conn.execute("SELECT upload_mode FROM users WHERE user_id = ?",
                           (int(user_id),)).fetchone()
        return bool(row["upload_mode"]) if row else False


# ==================================================
# ИСТОРИЯ ПРОСМОТРОВ (совместимость)
# ==================================================

def get_dashboard_stats():
    with conn_ctx() as conn:
        def n(sql):
            return int(conn.execute(sql).fetchone()[0] or 0)
        return {
            "users": n("SELECT COUNT(*) FROM users"),
            "content": n("SELECT COUNT(*) FROM content WHERE status != 'deleted'"),
            "referrals": n("SELECT COUNT(*) FROM referrals"),
            "pending": n("SELECT COUNT(*) FROM content WHERE status = 'pending'"),
            "approved": n("SELECT COUNT(*) FROM content WHERE status = 'approved'"),
            "blocked": n("SELECT COUNT(*) FROM blocked_users"),
            "coins": get_total_coins(),
        }
