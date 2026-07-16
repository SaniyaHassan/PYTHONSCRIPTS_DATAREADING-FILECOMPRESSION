"""Archive catalog and compression-log persistence.

Two audit tables live in the same database as the data:

- the **catalog** is the authoritative record of every archive — its identity,
  provenance, sizes, checksum, and lifecycle status;
- the **compression log** is a lighter, append-only trail of each compression
  event, kept separate so log reads never contend with catalog updates.

Both are created on demand so a read before the first archive returns an empty
list instead of a "no such table" error.
"""

from __future__ import annotations

from .config import Config
from .database import Database
from .models import ArchiveRecord

_CATALOG_COLUMNS = [
    "batch_id", "source_table", "archive_table", "filename", "path",
    "start_ts", "end_ts", "rows", "csv_bytes", "gz_bytes", "ratio",
    "checksum", "created_at", "status", "notes", "archive_column",
]

_ARCHIVE_COLUMN_TYPES = {
    "sqlserver": "NVARCHAR(200) NULL",
    "postgresql": "VARCHAR(200)",
    "mysql": "VARCHAR(200)",
    "sqlite": "TEXT",
}


def _catalog_ddl(db: Database, table: str) -> str:
    ident = db.quote_ident(table)
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        return (
            f"CREATE TABLE {ident} ("
            "batch_id NVARCHAR(64) NOT NULL PRIMARY KEY, "
            "source_table NVARCHAR(200) NOT NULL, archive_table NVARCHAR(200) NOT NULL, "
            "filename NVARCHAR(255) NOT NULL, path NVARCHAR(1000) NOT NULL, "
            "start_ts NVARCHAR(40) NULL, end_ts NVARCHAR(40) NULL, "
            "rows INT NOT NULL, csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio DECIMAL(6,2) NOT NULL, checksum NVARCHAR(64) NOT NULL, "
            "created_at NVARCHAR(40) NOT NULL, status NVARCHAR(20) NOT NULL, "
            "notes NVARCHAR(1000) NULL, archive_column NVARCHAR(200) NULL)"
        )
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "batch_id VARCHAR(64) NOT NULL PRIMARY KEY, "
            "source_table VARCHAR(200) NOT NULL, archive_table VARCHAR(200) NOT NULL, "
            "filename VARCHAR(255) NOT NULL, path VARCHAR(1000) NOT NULL, "
            "start_ts VARCHAR(40), end_ts VARCHAR(40), rows INTEGER NOT NULL, "
            "csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio NUMERIC(6,2) NOT NULL, checksum VARCHAR(64) NOT NULL, "
            "created_at VARCHAR(40) NOT NULL, status VARCHAR(20) NOT NULL, "
            "notes VARCHAR(1000), archive_column VARCHAR(200))"
        )
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "batch_id VARCHAR(64) NOT NULL PRIMARY KEY, "
            "source_table VARCHAR(200) NOT NULL, archive_table VARCHAR(200) NOT NULL, "
            "filename VARCHAR(255) NOT NULL, path VARCHAR(1000) NOT NULL, "
            "start_ts VARCHAR(40), end_ts VARCHAR(40), `rows` INT NOT NULL, "
            "csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio DECIMAL(6,2) NOT NULL, checksum VARCHAR(64) NOT NULL, "
            "created_at VARCHAR(40) NOT NULL, status VARCHAR(20) NOT NULL, "
            "notes VARCHAR(1000), archive_column VARCHAR(200))"
        )
    return (
        f"CREATE TABLE IF NOT EXISTS {ident} ("
        "batch_id TEXT NOT NULL PRIMARY KEY, "
        "source_table TEXT NOT NULL, archive_table TEXT NOT NULL, "
        "filename TEXT NOT NULL, path TEXT NOT NULL, "
        "start_ts TEXT, end_ts TEXT, rows INTEGER NOT NULL, "
        "csv_bytes INTEGER NOT NULL, gz_bytes INTEGER NOT NULL, "
        "ratio REAL NOT NULL, checksum TEXT NOT NULL, "
        "created_at TEXT NOT NULL, status TEXT NOT NULL, notes TEXT, "
        "archive_column TEXT)"
    )


def _logs_ddl(db: Database, table: str) -> str:
    ident = db.quote_ident(table)
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        return (
            f"CREATE TABLE {ident} ("
            "log_id INT IDENTITY(1,1) PRIMARY KEY, batch_id NVARCHAR(64) NOT NULL, "
            "source_table NVARCHAR(200) NOT NULL, filename NVARCHAR(255) NOT NULL, "
            "rows INT NOT NULL, csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio DECIMAL(6,2) NOT NULL, created_at NVARCHAR(40) NOT NULL)"
        )
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "log_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
            "batch_id VARCHAR(64) NOT NULL, "
            "source_table VARCHAR(200) NOT NULL, filename VARCHAR(255) NOT NULL, "
            "rows INTEGER NOT NULL, csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio NUMERIC(6,2) NOT NULL, created_at VARCHAR(40) NOT NULL)"
        )
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "log_id INT AUTO_INCREMENT PRIMARY KEY, batch_id VARCHAR(64) NOT NULL, "
            "source_table VARCHAR(200) NOT NULL, filename VARCHAR(255) NOT NULL, "
            "`rows` INT NOT NULL, csv_bytes BIGINT NOT NULL, gz_bytes BIGINT NOT NULL, "
            "ratio DECIMAL(6,2) NOT NULL, created_at VARCHAR(40) NOT NULL)"
        )
    return (
        f"CREATE TABLE IF NOT EXISTS {ident} ("
        "log_id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL, "
        "source_table TEXT NOT NULL, filename TEXT NOT NULL, rows INTEGER NOT NULL, "
        "csv_bytes INTEGER NOT NULL, gz_bytes INTEGER NOT NULL, ratio REAL NOT NULL, "
        "created_at TEXT NOT NULL)"
    )


def _history_ddl(db: Database, table: str) -> str:
    ident = db.quote_ident(table)
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        return (
            f"CREATE TABLE {ident} ("
            "history_id INT IDENTITY(1,1) PRIMARY KEY, batch_id NVARCHAR(64) NOT NULL, "
            "source_table NVARCHAR(200) NOT NULL, threshold_days DECIMAL(10,2) NOT NULL, "
            "rows_archived INT NOT NULL, action NVARCHAR(30) NOT NULL, "
            "created_at NVARCHAR(40) NOT NULL)"
        )
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "history_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
            "batch_id VARCHAR(64) NOT NULL, "
            "source_table VARCHAR(200) NOT NULL, threshold_days NUMERIC(10,2) NOT NULL, "
            "rows_archived INTEGER NOT NULL, action VARCHAR(30) NOT NULL, "
            "created_at VARCHAR(40) NOT NULL)"
        )
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        return (
            f"CREATE TABLE IF NOT EXISTS {ident} ("
            "history_id INT AUTO_INCREMENT PRIMARY KEY, batch_id VARCHAR(64) NOT NULL, "
            "source_table VARCHAR(200) NOT NULL, threshold_days DECIMAL(10,2) NOT NULL, "
            "rows_archived INT NOT NULL, action VARCHAR(30) NOT NULL, "
            "created_at VARCHAR(40) NOT NULL)"
        )
    return (
        f"CREATE TABLE IF NOT EXISTS {ident} ("
        "history_id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL, "
        "source_table TEXT NOT NULL, threshold_days REAL NOT NULL, "
        "rows_archived INTEGER NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL)"
    )


def _table_exists(db: Database, table: str) -> bool:
    if db.dialect == "sqlite":
        return bool(
            db.query("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,))
        )
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        return bool(
            db.query(
                "SELECT 1 FROM information_schema.tables WHERE table_name = ?", (table,)
            )
        )
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        return bool(
            db.query(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = ?",
                (table,),
            )
        )
    return bool(  # pragma: no cover - needs SQL Server
        db.query("SELECT 1 FROM sys.tables WHERE name = ?", (table,))
    )


def _catalog_column_names(db: Database, table: str) -> set[str]:
    if db.dialect == "sqlite":
        rows = db.query(f"PRAGMA table_info({db.quote_ident(table)})")
        return {str(r["name"]).lower() for r in rows}
    rows = db.query(  # pragma: no cover - needs a non-SQLite server
        "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
        (table,),
    )
    return {str(r["column_name"]).lower() for r in rows}


def _migrate_catalog(db: Database, table: str) -> None:
    """Add ``archive_column`` to a catalog table created before it existed.

    Batches archived by the older schema keep a NULL here; the restorer falls
    back to inferring the column from the archive's own CSV header for those.
    """
    if "archive_column" in _catalog_column_names(db, table):
        return
    coltype = _ARCHIVE_COLUMN_TYPES.get(db.dialect, "TEXT")
    db.execute(
        f"ALTER TABLE {db.quote_ident(table)} "
        f"ADD {'COLUMN ' if db.dialect != 'sqlserver' else ''}"
        f"{db.quote_ident('archive_column')} {coltype}"
    )
    db.commit()


_HISTORY_ACTION_MIN_LEN = 30


def _action_column_len(db: Database, table: str) -> int | None:
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        rows = db.query(
            "SELECT c.max_length AS len FROM sys.columns c "
            "JOIN sys.tables t ON t.object_id = c.object_id "
            "WHERE t.name = ? AND c.name = 'action'",
            (table,),
        )
        # nvarchar reports max_length in bytes (2 per char)
        return int(rows[0]["len"]) // 2 if rows else None
    rows = db.query(  # pragma: no cover - needs a non-SQLite server
        "SELECT character_maximum_length AS len FROM information_schema.columns "
        "WHERE table_name = ? AND column_name = 'action'",
        (table,),
    )
    return int(rows[0]["len"]) if rows and rows[0]["len"] is not None else None


def _migrate_history(db: Database, table: str) -> None:
    """Widen ``action`` on a history table created before it needed to hold
    values longer than 20 chars (e.g. ``ARCHIVED_DELETED_SOURCE``, 23 chars).

    SQLite's TEXT columns have no length limit, so there's nothing to widen
    there; the other dialects need an explicit ALTER, and only if the
    existing column is actually too narrow.
    """
    if db.dialect == "sqlite":
        return
    current_len = _action_column_len(db, table)
    if current_len is not None and current_len >= _HISTORY_ACTION_MIN_LEN:
        return
    ident = db.quote_ident(table)
    action_col = db.quote_ident("action")
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        db.execute(f"ALTER TABLE {ident} ALTER COLUMN {action_col} NVARCHAR(30) NOT NULL")
    elif db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        db.execute(f"ALTER TABLE {ident} ALTER COLUMN {action_col} TYPE VARCHAR(30)")
    elif db.dialect == "mysql":  # pragma: no cover - needs MySQL
        db.execute(f"ALTER TABLE {ident} MODIFY COLUMN {action_col} VARCHAR(30) NOT NULL")
    db.commit()


def ensure_tables(db: Database, cfg: Config) -> None:
    catalog = cfg.get_str("catalog_table")
    logs = cfg.get_str("compression_logs_table")
    history = cfg.get_str("archive_history_table")
    if not _table_exists(db, catalog):
        db.execute(_catalog_ddl(db, catalog))
    else:
        _migrate_catalog(db, catalog)
    if not _table_exists(db, logs):
        db.execute(_logs_ddl(db, logs))
    if not _table_exists(db, history):
        db.execute(_history_ddl(db, history))
    else:
        _migrate_history(db, history)


def insert_archive_history(
    db: Database, cfg: Config, rec: ArchiveRecord, *, threshold_days: float, keep_source: bool
) -> None:
    """Record one audit-trail row for this archive run.

    This is deliberately separate from ``insert_archive`` (the detailed
    catalog entry with checksum/path/sizes): the history table is a lighter
    "what happened, to which table, and was the source kept or deleted"
    trail, meant for a quick human-readable review of past runs.
    """
    table = db.quote_ident(cfg.get_str("archive_history_table"))
    cols = ["batch_id", "source_table", "threshold_days", "rows_archived", "action", "created_at"]
    quoted = ", ".join(db.quote_ident(c) for c in cols)
    placeholders = ", ".join(["?"] * len(cols))
    action = "ARCHIVED_KEPT_SOURCE" if keep_source else "ARCHIVED_DELETED_SOURCE"
    db.execute(
        f"INSERT INTO {table} ({quoted}) VALUES ({placeholders})",
        [rec.batch_id, rec.source_table, threshold_days, rec.rows, action, rec.created_at],
    )


def insert_archive(db: Database, cfg: Config, rec: ArchiveRecord) -> None:
    table = db.quote_ident(cfg.get_str("catalog_table"))
    cols = ", ".join(db.quote_ident(c) for c in _CATALOG_COLUMNS)
    placeholders = ", ".join(["?"] * len(_CATALOG_COLUMNS))
    row = rec.to_row()
    db.execute(
        f"INSERT INTO {table} ({cols}) VALUES ({placeholders})",
        [row[c] for c in _CATALOG_COLUMNS],
    )


def insert_compression_log(db: Database, cfg: Config, rec: ArchiveRecord) -> None:
    table = db.quote_ident(cfg.get_str("compression_logs_table"))
    cols = ["batch_id", "source_table", "filename", "rows", "csv_bytes", "gz_bytes", "ratio", "created_at"]
    quoted = ", ".join(db.quote_ident(c) for c in cols)
    placeholders = ", ".join(["?"] * len(cols))
    db.execute(
        f"INSERT INTO {table} ({quoted}) VALUES ({placeholders})",
        [rec.batch_id, rec.source_table, rec.filename, rec.rows,
         rec.csv_bytes, rec.gz_bytes, rec.ratio, rec.created_at],
    )


def query_catalog(db: Database, cfg: Config, filters: dict | None = None) -> list[ArchiveRecord]:
    ensure_tables(db, cfg)
    table = db.quote_ident(cfg.get_str("catalog_table"))
    sql = f"SELECT * FROM {table}"
    conditions: list[str] = []
    params: list = []
    if filters:
        if filters.get("batch_id"):
            conditions.append(f"{db.quote_ident('batch_id')} = ?")
            params.append(filters["batch_id"])
        if filters.get("source_table"):
            conditions.append(f"{db.quote_ident('source_table')} = ?")
            params.append(filters["source_table"])
        if filters.get("status"):
            conditions.append(f"{db.quote_ident('status')} = ?")
            params.append(filters["status"])
        if filters.get("filename"):
            conditions.append(f"{db.quote_ident('filename')} LIKE ?")
            params.append(f"%{filters['filename']}%")
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += f" ORDER BY {db.quote_ident('created_at')} DESC"
    return [ArchiveRecord.from_row(r) for r in db.query(sql, params)]


def get_by_batch_id(db: Database, cfg: Config, batch_id: str) -> ArchiveRecord | None:
    rows = query_catalog(db, cfg, {"batch_id": batch_id})
    return rows[0] if rows else None


def find_by_data_date(
    db: Database, cfg: Config, data_date: str, *, status: str | None = "ACTIVE"
) -> list[ArchiveRecord]:
    """Every archive whose *source data* spans *data_date* (a YYYY-MM-DD day).

    Selection is on ``start_ts``/``end_ts`` — the min/max of the source rows'
    own timestamp column — so this answers "which archive holds the data that
    was in the database that day", not "which archive file was written then".
    Comparison is on the date prefix, so a batch whose span is stored with a
    time component still matches the day it starts or ends on.
    """
    day = str(data_date).strip()[:10]
    filters = {"status": status} if status else None
    matched = []
    for rec in query_catalog(db, cfg, filters):
        start = str(rec.start_ts)[:10] if rec.start_ts else None
        end = str(rec.end_ts)[:10] if rec.end_ts else None
        if start is None or end is None:
            continue
        if start <= day <= end:
            matched.append(rec)
    return matched


def query_logs(db: Database, cfg: Config, filters: dict | None = None) -> list[dict]:
    ensure_tables(db, cfg)
    table = db.quote_ident(cfg.get_str("compression_logs_table"))
    sql = f"SELECT * FROM {table}"
    conditions: list[str] = []
    params: list = []
    if filters:
        if filters.get("batch_id"):
            conditions.append(f"{db.quote_ident('batch_id')} = ?")
            params.append(filters["batch_id"])
        if filters.get("filename"):
            conditions.append(f"{db.quote_ident('filename')} LIKE ?")
            params.append(f"%{filters['filename']}%")
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += f" ORDER BY {db.quote_ident('created_at')} DESC"
    return db.query(sql, params)


def update_status(db: Database, cfg: Config, batch_id: str, status: str, notes: str | None = None) -> None:
    table = db.quote_ident(cfg.get_str("catalog_table"))
    sql = f"UPDATE {table} SET {db.quote_ident('status')} = ?"
    params: list = [status]
    if notes is not None:
        sql += f", {db.quote_ident('notes')} = ?"
        params.append(notes)
    sql += f" WHERE {db.quote_ident('batch_id')} = ?"
    params.append(batch_id)
    db.execute(sql, params)
