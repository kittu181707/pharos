"""Pluggable storage backend supporting SQLite and PostgreSQL dialects with connection pooling and migrations."""
from __future__ import annotations

import hashlib
import os
import queue
import re
import sqlite3
import threading
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Literal, Optional, Sequence

Dialect = Literal["sqlite", "postgresql"]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class DatabaseConfig:
    """Parsed database connection configuration."""

    url: str
    dialect: Dialect
    sqlite_path: Optional[str] = None
    pool_size: int = 5

    @property
    def is_memory(self) -> bool:
        return self.dialect == "sqlite" and self.sqlite_path == ":memory:"


def parse_database_url(url: Optional[str] = None, *, pool_size: int = 5) -> DatabaseConfig:
    """Resolve `PHAROS_DATABASE_URL` / `PHAROS_DB` or a file path into a DatabaseConfig."""
    raw = (
        url
        or os.environ.get("PHAROS_DATABASE_URL")
        or os.environ.get("PHAROS_DB")
        or str(Path("data") / "pharos.db")
    )
    lowered = raw.lower()
    if lowered.startswith("postgresql://") or lowered.startswith("postgres://"):
        return DatabaseConfig(url=raw, dialect="postgresql", pool_size=max(1, pool_size))
    if lowered.startswith("sqlite:///"):
        path_part = raw[len("sqlite:///"):]
        if path_part == ":memory:":
            return DatabaseConfig(url=raw, dialect="sqlite", sqlite_path=":memory:", pool_size=1)
        return DatabaseConfig(url=raw, dialect="sqlite", sqlite_path=path_part, pool_size=max(1, pool_size))
    if raw == ":memory:":
        return DatabaseConfig(url="sqlite:///:memory:", dialect="sqlite", sqlite_path=":memory:", pool_size=1)
    return DatabaseConfig(url=f"sqlite:///{raw}", dialect="sqlite", sqlite_path=raw, pool_size=max(1, pool_size))


# ---------------------------------------------------------------------------
# Dialect-neutral SQL & DDL helpers
# ---------------------------------------------------------------------------

def adapt_sql(sql: str, dialect: Dialect) -> str:
    """Translate `?` placeholders to `%s` for PostgreSQL while ignoring string literals."""
    if dialect == "sqlite":
        return sql
    out: list[str] = []
    in_single = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def adapt_ddl(ddl: str, dialect: Dialect) -> str:
    """Adapt SQLite-flavored DDL statements for PostgreSQL."""
    if dialect == "sqlite":
        return ddl
    adapted = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "BIGSERIAL PRIMARY KEY",
        ddl,
        flags=re.IGNORECASE,
    )
    adapted = re.sub(r"\bREAL\b", "DOUBLE PRECISION", adapted, flags=re.IGNORECASE)
    return adapted


def upsert_sql(
    table: str,
    columns: Sequence[str],
    conflict_cols: Sequence[str],
    update_cols: Sequence[str],
    dialect: Dialect = "sqlite",
) -> str:
    """Build a dialect-neutral INSERT ... ON CONFLICT DO UPDATE statement."""
    placeholder = "?" if dialect == "sqlite" else "%s"
    cols_sql = ", ".join(columns)
    vals_sql = ", ".join(placeholder for _ in columns)
    conflict_sql = ", ".join(conflict_cols)
    if not update_cols:
        return f"INSERT INTO {table}({cols_sql}) VALUES ({vals_sql}) ON CONFLICT({conflict_sql}) DO NOTHING"
    updates_sql = ", ".join(f"{col}=excluded.{col}" for col in update_cols)
    return (
        f"INSERT INTO {table}({cols_sql}) VALUES ({vals_sql}) "
        f"ON CONFLICT({conflict_sql}) DO UPDATE SET {updates_sql}"
    )


# ---------------------------------------------------------------------------
# Connection Pool & Storage Backend Abstraction
# ---------------------------------------------------------------------------

class StorageBackend(ABC):
    """Abstract pluggable storage backend."""

    dialect: Dialect
    config: DatabaseConfig

    @abstractmethod
    @contextmanager
    def connection(self) -> Iterator[Any]:
        """Yield a DB-API compatible connection, committing on exit or rolling back on error."""

    @abstractmethod
    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[Any]:
        """Yield a connection pinned for an explicit transaction."""

    @abstractmethod
    def execute(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> Any:
        """Execute a statement using dialect-adapted SQL."""

    @abstractmethod
    def execute_ddl(self, conn: Any, ddl: str) -> None:
        """Execute one or more DDL statements."""

    @abstractmethod
    def fetchone(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
        """Execute a query and return a single row as a dict, or None."""

    @abstractmethod
    def fetchall(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        """Execute a query and return all rows as a list of dicts."""

    @abstractmethod
    def column_exists(self, conn: Any, table: str, column: str) -> bool:
        """Return True if `column` exists on `table`."""

    @abstractmethod
    def close(self) -> None:
        """Close all pooled connections."""


class SQLiteBackend(StorageBackend):
    """SQLite storage backend with thread-safe connection pooling."""

    dialect: Dialect = "sqlite"

    def __init__(self, config: DatabaseConfig) -> None:
        self.config = config
        self.path = config.sqlite_path or ":memory:"
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._tx = threading.local()
        self._mem: Optional[sqlite3.Connection] = None
        self._pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(maxsize=max(1, config.pool_size))
        self._closed = False

    def _new_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        if self.path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _acquire(self) -> sqlite3.Connection:
        if self.path == ":memory:":
            if self._mem is None:
                self._mem = self._new_conn()
            return self._mem
        try:
            return self._pool.get_nowait()
        except queue.Empty:
            return self._new_conn()

    def _release(self, conn: sqlite3.Connection) -> None:
        if self.path == ":memory:":
            return
        if self._closed:
            conn.close()
            return
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        active = getattr(self._tx, "connection", None)
        if active is not None:
            yield active
            return
        if self.path == ":memory:":
            with self._lock:
                conn = self._acquire()
                try:
                    yield conn
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
            return

        conn = self._acquire()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            self._release(conn)

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        active = getattr(self._tx, "connection", None)
        if active is not None:
            yield active
            return
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._tx.connection = conn
            try:
                yield conn
            finally:
                del self._tx.connection

    def execute(self, conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        return conn.execute(sql, tuple(params))

    def execute_ddl(self, conn: sqlite3.Connection, ddl: str) -> None:
        # Split statements safely for SQLite execution inside an existing transaction if active
        for stmt in _split_sql_statements(ddl):
            conn.execute(stmt)

    def fetchone(self, conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
        row = conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row is not None else None

    def fetchall(self, conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def column_exists(self, conn: sqlite3.Connection, table: str, column: str) -> bool:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return any(r["name"] == column for r in rows)

    def close(self) -> None:
        self._closed = True
        if self._mem is not None:
            self._mem.close()
            self._mem = None
        while True:
            try:
                conn = self._pool.get_nowait()
                conn.close()
            except queue.Empty:
                break


class PostgresBackend(StorageBackend):
    """PostgreSQL storage backend with connection pooling and lazy driver loading."""

    dialect: Dialect = "postgresql"

    def __init__(
        self,
        config: DatabaseConfig,
        *,
        connect_fn: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.config = config
        self._connect_fn = connect_fn
        self._pool: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=max(1, config.pool_size))
        self._tx = threading.local()
        self._closed = False

    def _resolve_connect_fn(self) -> Callable[[str], Any]:
        if self._connect_fn is not None:
            return self._connect_fn
        try:
            import psycopg  # type: ignore[import-not-found]
            return psycopg.connect
        except ImportError:
            try:
                import psycopg2  # type: ignore[import-not-found]
                return psycopg2.connect
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL driver (psycopg or psycopg2) is required for postgresql:// URLs."
                ) from exc

    def _acquire(self) -> Any:
        try:
            return self._pool.get_nowait()
        except queue.Empty:
            fn = self._resolve_connect_fn()
            return fn(self.config.url)

    def _release(self, conn: Any) -> None:
        if self._closed:
            conn.close()
            return
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[Any]:
        active = getattr(self._tx, "connection", None)
        if active is not None:
            yield active
            return
        conn = self._acquire()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            self._release(conn)

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[Any]:
        active = getattr(self._tx, "connection", None)
        if active is not None:
            yield active
            return
        with self.connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN" if write else "BEGIN READ ONLY")
            self._tx.connection = conn
            try:
                yield conn
            finally:
                del self._tx.connection

    def execute(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = conn.cursor()
        cur.execute(adapt_sql(sql, "postgresql"), tuple(params))
        return cur

    def execute_ddl(self, conn: Any, ddl: str) -> None:
        cur = conn.cursor()
        for stmt in _split_sql_statements(adapt_ddl(ddl, "postgresql")):
            cur.execute(stmt)

    def _rows_to_dicts(self, cur: Any, rows: Sequence[Any]) -> list[dict[str, Any]]:
        if not rows:
            return []
        if isinstance(rows[0], dict):
            return [dict(r) for r in rows]
        cols = [d[0] for d in (cur.description or [])]
        return [dict(zip(cols, r)) for r in rows]

    def fetchone(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
        cur = self.execute(conn, sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        return self._rows_to_dicts(cur, [row])[0]

    def fetchall(self, conn: Any, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        cur = self.execute(conn, sql, params)
        rows = cur.fetchall()
        return self._rows_to_dicts(cur, rows)

    def column_exists(self, conn: Any, table: str, column: str) -> bool:
        row = self.fetchone(
            conn,
            "SELECT 1 AS found FROM information_schema.columns WHERE table_name=? AND column_name=?",
            (table, column),
        )
        return row is not None

    def close(self) -> None:
        self._closed = True
        while True:
            try:
                conn = self._pool.get_nowait()
                conn.close()
            except queue.Empty:
                break


_BACKEND_REGISTRY: dict[str, Callable[[DatabaseConfig], StorageBackend]] = {}


def register_backend(scheme: str, factory: Callable[[DatabaseConfig], StorageBackend]) -> None:
    """Register a custom storage backend factory for a URL scheme or dialect."""
    _BACKEND_REGISTRY[scheme.lower()] = factory


def create_backend(
    url: Optional[str] = None,
    *,
    pool_size: int = 5,
    connect_fn: Optional[Callable[[str], Any]] = None,
) -> StorageBackend:
    """Instantiate the appropriate StorageBackend from URL or environment."""
    config = parse_database_url(url, pool_size=pool_size)
    if config.dialect in _BACKEND_REGISTRY:
        return _BACKEND_REGISTRY[config.dialect](config)
    if config.dialect == "postgresql":
        return PostgresBackend(config, connect_fn=connect_fn)
    return SQLiteBackend(config)


def _split_sql_statements(sql: str) -> list[str]:
    """Split a multi-statement SQL script into non-empty statements."""
    statements: list[str] = []
    current: list[str] = []
    in_single = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            current.append(ch)
            if in_single and i + 1 < len(sql) and sql[i + 1] == "'":
                current.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == ";" and not in_single:
            stmt = "".join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
        else:
            current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


# ---------------------------------------------------------------------------
# Versioned Schema Migrations
# ---------------------------------------------------------------------------

MIGRATIONS_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  applied_at TEXT NOT NULL,
  checksum TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: Optional[str] = None
    fn: Optional[Callable[[StorageBackend, Any], None]] = None

    def checksum(self) -> str:
        payload = f"{self.version}:{self.name}:{self.sql or '<callable>'}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SchemaMigrator:
    """Forward-only versioned schema migrator using `schema_migrations`."""

    def __init__(self, backend: StorageBackend, migrations: Sequence[Migration]) -> None:
        self.backend = backend
        self.migrations = sorted(migrations, key=lambda m: m.version)

    def ensure_migrations_table(self) -> None:
        with self.backend.connection() as conn:
            self.backend.execute_ddl(conn, MIGRATIONS_TABLE_DDL)

    def applied_versions(self) -> dict[int, dict[str, Any]]:
        self.ensure_migrations_table()
        with self.backend.connection() as conn:
            rows = self.backend.fetchall(
                conn,
                "SELECT version, name, applied_at, checksum FROM schema_migrations ORDER BY version",
            )
        return {int(r["version"]): r for r in rows}

    def current_version(self) -> int:
        applied = self.applied_versions()
        return max(applied.keys()) if applied else 0

    def pending_migrations(self, target_version: Optional[int] = None) -> list[Migration]:
        applied = self.applied_versions()
        pending = [m for m in self.migrations if m.version not in applied]
        if target_version is not None:
            pending = [m for m in pending if m.version <= target_version]
        return pending

    def migrate(self, target_version: Optional[int] = None) -> list[int]:
        """Apply all pending migrations up to `target_version` and return applied version numbers."""
        pending = self.pending_migrations(target_version=target_version)
        applied_now: list[int] = []
        for mig in pending:
            with self.backend.transaction(write=True) as conn:
                # SQLite's BEGIN IMMEDIATE serializes this check with the DDL and
                # ledger insert. Another writer may have applied it since the scan.
                if self.backend.fetchone(
                    conn, "SELECT version FROM schema_migrations WHERE version = ?", (mig.version,)
                ) is not None:
                    continue
                if mig.sql:
                    self.backend.execute_ddl(conn, mig.sql)
                if mig.fn is not None:
                    mig.fn(self.backend, conn)
                self.backend.execute(
                    conn,
                    "INSERT INTO schema_migrations(version, name, applied_at, checksum) VALUES (?,?,?,?)",
                    (mig.version, mig.name, utc_now_iso(), mig.checksum()),
                )
            applied_now.append(mig.version)
        return applied_now
