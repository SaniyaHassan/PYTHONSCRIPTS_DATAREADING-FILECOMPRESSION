"""The database abstraction and its backends.

One ``Database`` interface hides the dialect. Every backend accepts ``?``
placeholders and returns rows as plain dicts, so every module above this file is
dialect-neutral — it never learns which engine it is talking to.

- ``SqliteDemoDatabase`` needs nothing beyond the standard library and can seed a
  realistic hospital schema, so the whole pipeline runs with zero external
  services. ``SqliteDatabase`` is the same plumbing pointed at a real file with
  no seeding.
- ``SqlServerDatabase`` (pyodbc), ``PostgresDatabase`` (psycopg2), and
  ``MySqlDatabase`` (pymysql) each import their driver lazily, so importing this
  module never requires any of those drivers to be present. PostgreSQL and MySQL
  drivers use ``%s`` placeholders, so those two backends translate this
  codebase's ``?`` placeholders to ``%s`` at the driver boundary — nothing above
  this file ever sees ``%s``.
"""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator, Sequence

from .config import Config
from .errors import DatabaseError
from .utils import valid_identifier

_TEMPORAL_HINTS = ("date", "time", "datetime", "timestamp", "smalldatetime")


class Database(ABC):
    """Backend-neutral database handle.

    Implementations translate ``?`` placeholders and dict-row results into
    whatever the underlying driver needs. Identifiers passed to ``quote_ident``
    are validated before quoting — that is the guard that keeps table and column
    names (which cannot be parameterized) from carrying an injection.
    """

    dialect: str = "base"

    @abstractmethod
    def query(self, sql: str, params: Sequence = ()) -> list[dict]:
        ...

    @abstractmethod
    def query_stream(self, sql: str, params: Sequence = (), batch_size: int = 2000) -> Iterator[dict]:
        """Yield rows one at a time instead of materializing the whole result.

        For a query.py-style ``SELECT * FROM huge_table WHERE ...`` this keeps
        memory bounded to roughly one *batch_size* worth of rows regardless of
        how many millions of rows match, which is the only sane way to export
        a table like a 100M+ row log table to CSV.
        """
        ...

    @abstractmethod
    def execute(self, sql: str, params: Sequence = ()) -> int:
        ...

    @abstractmethod
    def executemany(self, sql: str, seq: Sequence[Sequence]) -> int:
        ...

    @abstractmethod
    def begin(self) -> None:
        ...

    @abstractmethod
    def commit(self) -> None:
        ...

    @abstractmethod
    def rollback(self) -> None:
        ...

    @abstractmethod
    def close(self) -> None:
        ...

    def quote_ident(self, name: str) -> str:
        if not valid_identifier(name):
            raise DatabaseError(
                f"Refusing to use unsafe SQL identifier: {name!r}. "
                f"Identifiers must match a letter/underscore followed by "
                f"letters, digits, or underscores."
            )
        if self.dialect == "sqlserver":
            return f"[{name}]"
        if self.dialect == "mysql":
            return f"`{name}`"
        # postgresql and sqlite both use ANSI double quotes.
        return f'"{name}"'

    def qualify(self, table: str) -> str:
        """Quote a possibly schema-qualified table name (schema.table)."""
        parts = table.split(".")
        return ".".join(self.quote_ident(p) for p in parts)

    @staticmethod
    def placeholder_row(n: int) -> str:
        return "(" + ", ".join(["?"] * n) + ")"


def translate_placeholders(sql: str) -> str:
    """Rewrite this codebase's ``?`` placeholders into ``%s`` for DB-API drivers
    that use pyformat/format paramstyle (psycopg2, pymysql).

    Those drivers also treat a literal ``%`` as the start of a format spec, so
    any pre-existing ``%`` must be doubled first. This codebase never embeds a
    literal ``?`` inside a SQL string literal, so a plain positional swap is
    safe.
    """
    return sql.replace("%", "%%").replace("?", "%s")


class _SqliteBase(Database):
    """Shared sqlite3 plumbing for both the demo and the real file backends."""

    dialect = "sqlite"

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._path = str(path)
        try:
            self._conn = sqlite3.connect(self._path)
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not open SQLite database {self._path}: {exc}") from exc
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def query(self, sql: str, params: Sequence = ()) -> list[dict]:
        cur = self._conn.execute(sql, tuple(params))
        rows = cur.fetchall()
        cur.close()
        return [dict(r) for r in rows]

    def query_stream(self, sql: str, params: Sequence = (), batch_size: int = 2000) -> Iterator[dict]:
        cur = self._conn.execute(sql, tuple(params))
        try:
            while True:
                batch = cur.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    yield dict(row)
        finally:
            cur.close()

    def execute(self, sql: str, params: Sequence = ()) -> int:
        cur = self._conn.execute(sql, tuple(params))
        count = cur.rowcount
        cur.close()
        return count

    def executemany(self, sql: str, seq: Sequence[Sequence]) -> int:
        cur = self._conn.executemany(sql, [tuple(r) for r in seq])
        count = cur.rowcount
        cur.close()
        return count

    def begin(self) -> None:
        # sqlite3 opens an implicit transaction on the first DML; make it explicit
        # so begin/commit/rollback read the same across every backend.
        if not self._conn.in_transaction:
            self._conn.execute("BEGIN")

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


class SqliteDatabase(_SqliteBase):
    """Real file-based SQLite backend — opens the configured path, no seeding."""


class SqliteDemoDatabase(_SqliteBase):
    """Offline demo backend on SQLite. Seeds a hospital-style schema."""

    def seed_demo(self, patients: int = 240) -> None:
        """Create and populate the demo schema.

        The ``patients`` table deliberately carries both a business date (``dob``)
        and a lifecycle date (``created_date``) so the analyzer has a real choice
        to get right. ``created_date`` values span from well over a year ago up to
        today, so age-based archival always has candidate rows.
        """
        self._conn.executescript(
            """
            DROP TABLE IF EXISTS visits;
            DROP TABLE IF EXISTS patients;
            CREATE TABLE patients (
                patient_id   INTEGER PRIMARY KEY,
                full_name    TEXT NOT NULL,
                dob          DATE,
                created_date DATETIME NOT NULL,
                updated_date DATETIME,
                diagnosis    TEXT
            );
            CREATE TABLE visits (
                visit_id   INTEGER PRIMARY KEY,
                patient_id INTEGER NOT NULL,
                visit_date DATETIME NOT NULL,
                notes      TEXT
            );
            """
        )
        base = datetime.now()
        diagnoses = ["Hypertension", "Type 2 Diabetes", "Asthma", "Migraine", "Anemia"]
        rows = []
        for i in range(1, patients + 1):
            # Spread created_date from ~600 days ago to today.
            age_days = (i * 600) // patients
            created = base - timedelta(days=age_days, hours=i % 24)
            dob = base - timedelta(days=365 * 20 + i * 37)
            rows.append(
                (
                    i,
                    f"Patient {i:04d}",
                    dob.date().isoformat(),
                    created.replace(microsecond=0).isoformat(sep=" "),
                    created.replace(microsecond=0).isoformat(sep=" "),
                    diagnoses[i % len(diagnoses)],
                )
            )
        self._conn.executemany(
            "INSERT INTO patients "
            "(patient_id, full_name, dob, created_date, updated_date, diagnosis) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        visit_rows = []
        vid = 1
        for i in range(1, patients + 1):
            for _ in range(i % 3):
                visit_day = base - timedelta(days=(i * 7) % 500)
                visit_rows.append(
                    (vid, i, visit_day.replace(microsecond=0).isoformat(sep=" "), "routine")
                )
                vid += 1
        self._conn.executemany(
            "INSERT INTO visits (visit_id, patient_id, visit_date, notes) VALUES (?, ?, ?, ?)",
            visit_rows,
        )
        self._conn.commit()


class SqlServerDatabase(Database):
    """Production backend over SQL Server via pyodbc (imported lazily)."""

    dialect = "sqlserver"

    def __init__(self, cfg: Config) -> None:
        try:
            import pyodbc  # noqa: PLC0415  (lazy: absent driver must not break the demo)
        except ImportError as exc:
            raise DatabaseError(
                "The SQL Server backend needs pyodbc. Install it with "
                "'pip install pyodbc' and an ODBC driver, or use --backend demo."
            ) from exc

        driver = cfg.get_str("driver") or "ODBC Driver 18 for SQL Server"
        parts = [
            f"DRIVER={{{driver}}}",
            f"SERVER={cfg.get_str('server')}",
            f"DATABASE={cfg.get_str('database')}",
        ]
        user = cfg.get_str("user")
        if user:
            parts.append(f"UID={user}")
            parts.append(f"PWD={cfg.get_str('password')}")
        else:
            parts.append("Trusted_Connection=yes")
        parts.append("TrustServerCertificate=yes")
        conn_str = ";".join(parts)
        try:
            self._conn = pyodbc.connect(conn_str, autocommit=False)
        except pyodbc.Error as exc:  # pragma: no cover - needs a live server
            raise DatabaseError(f"Could not connect to SQL Server: {exc}") from exc

    def _rows_as_dicts(self, cursor) -> list[dict]:
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def query(self, sql: str, params: Sequence = ()) -> list[dict]:  # pragma: no cover
        cur = self._conn.cursor()
        cur.execute(sql, tuple(params))
        rows = self._rows_as_dicts(cur)
        cur.close()
        return rows

    def query_stream(self, sql: str, params: Sequence = (), batch_size: int = 2000) -> Iterator[dict]:  # pragma: no cover
        cur = self._conn.cursor()
        cur.execute(sql, tuple(params))
        columns = [d[0] for d in cur.description]
        try:
            while True:
                batch = cur.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    yield dict(zip(columns, row))
        finally:
            cur.close()

    def execute(self, sql: str, params: Sequence = ()) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.execute(sql, tuple(params))
        count = cur.rowcount
        cur.close()
        return count

    def executemany(self, sql: str, seq: Sequence[Sequence]) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.fast_executemany = True
        cur.executemany(sql, [tuple(r) for r in seq])
        count = cur.rowcount
        cur.close()
        return count

    def begin(self) -> None:  # pragma: no cover
        pass  # pyodbc is already in a transaction under autocommit=False

    def commit(self) -> None:  # pragma: no cover
        self._conn.commit()

    def rollback(self) -> None:  # pragma: no cover
        self._conn.rollback()

    def close(self) -> None:  # pragma: no cover
        self._conn.close()


class PostgresDatabase(Database):
    """Production backend over PostgreSQL via psycopg2 (imported lazily)."""

    dialect = "postgresql"

    def __init__(self, cfg: Config) -> None:
        try:
            import psycopg2  # noqa: PLC0415  (lazy: absent driver must not break the demo)
            import psycopg2.extras  # noqa: PLC0415
        except ImportError as exc:
            raise DatabaseError(
                "The PostgreSQL backend needs psycopg2. Install it with "
                "'pip install psycopg2-binary', or use --backend demo."
            ) from exc

        self._extras = psycopg2.extras
        port = cfg.get_str("port") or "5432"
        try:
            self._conn = psycopg2.connect(
                host=cfg.get_str("host"),
                port=int(port),
                dbname=cfg.get_str("database"),
                user=cfg.get_str("user"),
                password=cfg.get_str("password"),
            )
            self._conn.autocommit = False
        except psycopg2.Error as exc:  # pragma: no cover - needs a live server
            raise DatabaseError(f"Could not connect to PostgreSQL: {exc}") from exc

    def query(self, sql: str, params: Sequence = ()) -> list[dict]:  # pragma: no cover
        cur = self._conn.cursor(cursor_factory=self._extras.RealDictCursor)
        cur.execute(translate_placeholders(sql), tuple(params))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        return rows

    def query_stream(self, sql: str, params: Sequence = (), batch_size: int = 2000) -> Iterator[dict]:  # pragma: no cover
        # A plain psycopg2 cursor buffers the *entire* result set client-side the
        # moment execute() runs, so fetchmany() on it wouldn't help at all -- a
        # named cursor is what actually makes the server hold the result set and
        # send it in batches.
        cur = self._conn.cursor(
            name=f"dbarchive_stream_{id(self)}", cursor_factory=self._extras.RealDictCursor
        )
        cur.itersize = batch_size
        cur.execute(translate_placeholders(sql), tuple(params))
        try:
            for row in cur:
                yield dict(row)
        finally:
            cur.close()

    def execute(self, sql: str, params: Sequence = ()) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.execute(translate_placeholders(sql), tuple(params))
        count = cur.rowcount
        cur.close()
        return count

    def executemany(self, sql: str, seq: Sequence[Sequence]) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.executemany(translate_placeholders(sql), [tuple(r) for r in seq])
        count = cur.rowcount
        cur.close()
        return count

    def begin(self) -> None:  # pragma: no cover
        pass  # psycopg2 is already in a transaction under autocommit=False

    def commit(self) -> None:  # pragma: no cover
        self._conn.commit()

    def rollback(self) -> None:  # pragma: no cover
        self._conn.rollback()

    def close(self) -> None:  # pragma: no cover
        self._conn.close()


class MySqlDatabase(Database):
    """Production backend over MySQL via pymysql (imported lazily)."""

    dialect = "mysql"

    def __init__(self, cfg: Config) -> None:
        try:
            import pymysql  # noqa: PLC0415  (lazy: absent driver must not break the demo)
            import pymysql.cursors  # noqa: PLC0415
        except ImportError as exc:
            raise DatabaseError(
                "The MySQL backend needs pymysql. Install it with "
                "'pip install pymysql', or use --backend demo."
            ) from exc

        self._cursors = pymysql.cursors
        port = cfg.get_str("port") or "3306"
        try:
            self._conn = pymysql.connect(
                host=cfg.get_str("host"),
                port=int(port),
                database=cfg.get_str("database"),
                user=cfg.get_str("user"),
                password=cfg.get_str("password"),
                autocommit=False,
            )
        except pymysql.Error as exc:  # pragma: no cover - needs a live server
            raise DatabaseError(f"Could not connect to MySQL: {exc}") from exc

    def query(self, sql: str, params: Sequence = ()) -> list[dict]:  # pragma: no cover
        cur = self._conn.cursor(self._cursors.DictCursor)
        cur.execute(translate_placeholders(sql), tuple(params))
        rows = [dict(r) for r in cur.fetchall()]
        cur.close()
        return rows

    def query_stream(self, sql: str, params: Sequence = (), batch_size: int = 2000) -> Iterator[dict]:  # pragma: no cover
        # DictCursor buffers the whole result client-side on execute(); SSDictCursor
        # is pymysql's server-side cursor and is what actually streams from MySQL.
        cur = self._conn.cursor(self._cursors.SSDictCursor)
        cur.execute(translate_placeholders(sql), tuple(params))
        try:
            while True:
                batch = cur.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    yield dict(row)
        finally:
            cur.close()

    def execute(self, sql: str, params: Sequence = ()) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.execute(translate_placeholders(sql), tuple(params))
        count = cur.rowcount
        cur.close()
        return count

    def executemany(self, sql: str, seq: Sequence[Sequence]) -> int:  # pragma: no cover
        cur = self._conn.cursor()
        cur.executemany(translate_placeholders(sql), [tuple(r) for r in seq])
        count = cur.rowcount
        cur.close()
        return count

    def begin(self) -> None:  # pragma: no cover
        self._conn.begin()

    def commit(self) -> None:  # pragma: no cover
        self._conn.commit()

    def rollback(self) -> None:  # pragma: no cover
        self._conn.rollback()

    def close(self) -> None:  # pragma: no cover
        self._conn.close()


def make_database(cfg: Config) -> Database:
    """Return the backend named by ``cfg['backend']``."""
    backend = cfg.get_str("backend")
    if backend == "demo":
        db = SqliteDemoDatabase(cfg.get_str("database"))
        if not db.query("SELECT name FROM sqlite_master WHERE type='table' AND name='patients'"):
            db.seed_demo()
        return db
    if backend == "sqlite":
        return SqliteDatabase(cfg.get_str("database"))
    if backend == "sqlserver":
        return SqlServerDatabase(cfg)
    if backend == "postgresql":
        return PostgresDatabase(cfg)
    if backend == "mysql":
        return MySqlDatabase(cfg)
    raise DatabaseError(
        f"Unknown backend {backend!r}. Use one of: "
        f"demo, sqlite, sqlserver, postgresql, mysql."
    )


def is_temporal_type(data_type: str) -> bool:
    lowered = data_type.lower()
    return any(hint in lowered for hint in _TEMPORAL_HINTS)
