"""A narrow SQLite-compatible DB-API adapter for PostgreSQL.

The application uses SQLite's qmark placeholders, row indexing and lastrowid.
This adapter is intentionally opt-in (DATABASE_URL set); local/test installs
continue to use sqlite3. PostgreSQL schema names are fixed by callers, never
user input. SQL translation is kept small and covered by unit tests.
"""
from __future__ import annotations

import re
import sqlite3
from threading import Lock
from collections.abc import Mapping


_POOL_LOCK = Lock()
_POOLS = {}

_AUTO_ID_COLUMNS = {
    "auto_posts": "id",
    "content": "id",
    "upload_drafts": "id",
    "content_reports": "id",
    "watch_history": "id",
    "views_log": "id",
    "economy_transactions": "id",
    "admin_logs": "id",
    "vip_grants": "id",
    "weekly_awards": "id",
    "donation_presets": "id",
    "game_rounds": "id",
    "user_gifts": "id",
    "payments": "id",
    "nexora_events": "id",
    "referral_milestones": "id",
    "referral_awards": "id",
    "dynamic_tasks": "task_id",
    "task_submissions": "id",
    "task_submission_files": "id",
    "support_tickets": "id",
    "support_messages": "id",
    "broadcasts": "id",
    "instance_log": "id",
    "mirror_submissions": "id",
    "nc_packages": "id",
    "support_payments": "id",
    "friend_goals": "id",
    "app_events": "id",
    "history": "id",
}


class CompatRow(Mapping):
    """Postgres row supporting both sqlite-style row[0] and row['column']."""

    __slots__ = ("_names", "_values", "_lookup")

    def __init__(self, names, values):
        self._names = tuple(names)
        self._values = tuple(values)
        self._lookup = {name: i for i, name in enumerate(self._names)}

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._lookup[key]]

    def __iter__(self):
        return iter(self._names)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return self._names


class Cursor:
    def __init__(self, cursor, lastrowid=None, buffered=None):
        self._cursor = cursor
        self._lastrowid = lastrowid
        self._buffered = buffered

    @property
    def lastrowid(self):
        return self._lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    def _row(self, row):
        if row is None:
            return None
        names = [d.name if hasattr(d, "name") else d[0] for d in (self._cursor.description or ())]
        return CompatRow(names, row)

    def fetchone(self):
        if self._buffered is not None:
            row, self._buffered = self._buffered, None
            return self._row(row)
        return self._row(self._cursor.fetchone())

    def fetchall(self):
        rows = []
        if self._buffered is not None:
            rows.append(self._buffered)
            self._buffered = None
        rows.extend(self._cursor.fetchall())
        return [self._row(row) for row in rows]

    def fetchmany(self, size=None):
        rows = []
        if self._buffered is not None and (size is None or size > 0):
            rows.append(self._buffered)
            self._buffered = None
            if size is not None:
                size -= 1
        rows.extend(self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany())
        return [self._row(row) for row in rows]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row

    def close(self):
        self._cursor.close()


_INSERT = re.compile(r"^\s*INSERT(?:\s+OR\s+(?:IGNORE|REPLACE))?\s+INTO\s+([\w\"`]+)", re.I)


def _replace_unquoted_tokens(sql: str, replacements) -> str:
    """Replace tokens only in SQL code, never in string/identifier literals or comments."""
    out = []
    i = 0
    quote = None
    line_comment = False
    block_comment = False
    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""
        if line_comment:
            out.append(ch)
            if ch == "\n":
                line_comment = False
            i += 1
        elif block_comment:
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                i += 2
                block_comment = False
            else:
                i += 1
        elif quote:
            out.append(ch)
            i += 1
            if ch == quote:
                if i < len(sql) and sql[i] == quote:
                    out.append(sql[i])
                    i += 1
                else:
                    quote = None
            elif ch == "\\\\" and quote == "'" and i < len(sql):
                out.append(sql[i])
                i += 1
        elif ch == "-" and nxt == "-":
            out.extend((ch, nxt))
            i += 2
            line_comment = True
        elif ch == "/" and nxt == "*":
            out.extend((ch, nxt))
            i += 2
            block_comment = True
        elif ch in ("'", '\"', "`"):
            quote = ch
            out.append(ch)
            i += 1
        else:
            match = next((pattern.match(sql, i) for pattern, _ in replacements
                          if pattern.match(sql, i)), None)
            if match:
                replacement = next(value for pattern, value in replacements if pattern.match(sql, i))
                out.append(replacement)
                i = match.end()
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def _replace_qmarks(sql: str) -> str:
    """Replace DB-API qmarks without touching quoted strings or SQL comments."""
    out = []
    i = 0
    quote = None
    line_comment = False
    block_comment = False
    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""
        if line_comment:
            out.append(ch)
            if ch == "\n":
                line_comment = False
        elif block_comment:
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                i += 1
                block_comment = False
        elif quote:
            out.append(ch)
            if ch == quote:
                if nxt == quote:
                    out.append(nxt)
                    i += 1
                else:
                    quote = None
            elif ch == "\\" and quote == "'" and nxt:
                out.append(nxt)
                i += 1
        elif ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
        elif ch == "-" and nxt == "-":
            out.extend((ch, nxt))
            i += 1
            line_comment = True
        elif ch == "/" and nxt == "*":
            out.extend((ch, nxt))
            i += 1
            block_comment = True
        elif ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql(sql: str, *, returning_id: bool = True) -> tuple[str, bool]:
    """Translate the SQLite subset used by this repository to PostgreSQL SQL."""
    text = sql.strip().rstrip(";")
    if not text:
        return text, False

    text = re.sub(r"\bBEGIN\s+IMMEDIATE\b", "BEGIN", text, flags=re.I)
    text = re.sub(r"\s+COLLATE\s+NOCASE\b", "", text, flags=re.I)
    text = re.sub(r"\bMAX\(\s*0\s*,", "GREATEST(0,", text, flags=re.I)
    # The application stores timestamps as sortable ISO strings. Keep that
    # contract on PostgreSQL instead of returning datetime objects or comparing
    # text parameters to TIMESTAMP columns. Do not rewrite literal/comment text.
    is_ddl = bool(re.match(r"^\s*(CREATE\s+TABLE|ALTER\s+TABLE)\b", text, re.I))
    text = _replace_unquoted_tokens(
        text, [(re.compile(r"\bCURRENT_TIMESTAMP\b", re.I), "(to_char(timezone('UTC', CURRENT_TIMESTAMP), 'YYYY-MM-DD HH24:MI:SS'))")]
    )
    if is_ddl:
        text = _replace_unquoted_tokens(
            text, [(re.compile(r"\bTIMESTAMP\b", re.I), "TEXT")]
        )

    # SQLite's conflict prefixes are rewritten before placeholder conversion.
    ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", text, re.I))
    text = re.sub(r"^(\s*)INSERT\s+OR\s+IGNORE\s+INTO\b", r"\1INSERT INTO", text, flags=re.I)
    if re.match(r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\b", text, re.I):
        raise sqlite3.NotSupportedError("Use an explicit PostgreSQL ON CONFLICT clause instead of INSERT OR REPLACE")

    if is_ddl:
        text = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", text, flags=re.I)
        text = re.sub(r"\bINTEGER\b", "BIGINT", text, flags=re.I)
        text = re.sub(r"\bAUTOINCREMENT\b", "", text, flags=re.I)

    if ignore and not re.search(r"\bON\s+CONFLICT\b", text, re.I):
        text += " ON CONFLICT DO NOTHING"

    table_match = _INSERT.match(text)
    add_returning = False
    if returning_id and table_match and not re.search(r"\bRETURNING\b", text, re.I):
        table = table_match.group(1).strip('"`').lower()
        id_column = _AUTO_ID_COLUMNS.get(table)
        if id_column:
            text += f" RETURNING {id_column}"
            add_returning = True

    return _replace_qmarks(text), add_returning


def _sqlite_error(exc):
    """Map psycopg errors into the exception family already handled by the app."""
    try:
        import psycopg
    except ImportError:
        return exc
    if isinstance(exc, psycopg.IntegrityError):
        return sqlite3.IntegrityError(str(exc))
    if isinstance(exc, psycopg.Error):
        return sqlite3.OperationalError(str(exc))
    return exc


class Connection:
    def __init__(self, raw, pool):
        self._raw = raw
        self._pool = pool
        self.row_factory = sqlite3.Row  # accepted for compatibility; CompatRow is always used
        self._closed = False

    def execute(self, sql, parameters=()):
        translated, added_returning = translate_sql(sql)
        try:
            cur = self._raw.execute(translated, tuple(parameters or ()))
            buffered = None
            lastrowid = None
            if added_returning:
                buffered = cur.fetchone()
                lastrowid = buffered[0] if buffered is not None else None
            return Cursor(cur, lastrowid=lastrowid, buffered=buffered)
        except Exception as exc:
            mapped = _sqlite_error(exc)
            if mapped is exc:
                raise
            raise mapped from exc

    def executemany(self, sql, seq_of_parameters):
        translated, added_returning = translate_sql(sql, returning_id=False)
        if added_returning:
            raise sqlite3.NotSupportedError("executemany with RETURNING is not supported by the compatibility adapter")
        try:
            # psycopg3 exposes executemany on cursors only, not on connections.
            cur = self._raw.cursor()
            cur.executemany(translated, seq_of_parameters)
            return Cursor(cur)
        except Exception as exc:
            mapped = _sqlite_error(exc)
            if mapped is exc:
                raise
            raise mapped from exc

    def executescript(self, script):
        cur = None
        for statement in script.split(";"):
            if statement.strip():
                cur = self.execute(statement)
        return cur

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def cursor(self):
        # sqlite3 cursors expose execute()/executemany(); mirror that by handing
        # back this connection instead of a psycopg cursor without those methods.
        return self

    def close(self):
        if not self._closed:
            self._closed = True
            try:
                from psycopg.pq import TransactionStatus
                if self._raw.info.transaction_status != TransactionStatus.IDLE:
                    self._raw.rollback()
            finally:
                self._pool.putconn(self._raw)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type:
                self.rollback()
            else:
                self.commit()
        finally:
            self.close()


def connect_postgres(url: str, schema: str) -> Connection:
    """Borrow a small per-serverless-instance pool connection for one schema."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", schema):
        raise ValueError("Invalid internal database schema name")
    try:
        from psycopg_pool import ConnectionPool
    except ImportError as exc:
        raise RuntimeError("Install psycopg[binary,pool] to use PostgreSQL") from exc

    key = (url, schema)
    with _POOL_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            def configure(raw):
                raw.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')

            pool = ConnectionPool(
                conninfo=url,
                # libpq applies the schema at connect time, so the session can
                # never inherit another pool's search_path.
                kwargs={"autocommit": True, "options": f"-c search_path={schema},public"},
                min_size=0,
                max_size=2,
                timeout=8,
                configure=configure,
                open=False,
            )
            pool.open(wait=False)
            _POOLS[key] = pool
    try:
        raw = pool.getconn(timeout=8)
    except Exception as exc:
        raise sqlite3.OperationalError("PostgreSQL connection pool is unavailable") from exc
    # Re-assert the schema for every borrow: cheap, and it keeps long-lived
    # pooled sessions from leaking a different search_path into this call.
    try:
        raw.execute(f'SET search_path TO "{schema}", public')
    except Exception as exc:
        try:
            pool.putconn(raw)
        finally:
            raise sqlite3.OperationalError("PostgreSQL schema could not be selected") from exc
    return Connection(raw, pool)


def connect(local_path, *, url: str = "", schema: str = ""):
    """Local SQLite for development; PostgreSQL when an explicit URL is configured."""
    if url:
        return connect_postgres(url, schema)
    conn = sqlite3.connect(str(local_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def is_remote(url: str = "") -> bool:
    return bool(url)


def table_columns(conn, table: str) -> set[str]:
    if isinstance(conn, Connection):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            raise ValueError("Invalid table name")
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ?",
            (table.lower(),),
        ).fetchall()
        return {r["column_name"] for r in rows}
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
