"""Schema discovery — dialect-specific SQL, one shared output shape."""

from __future__ import annotations

import shutil
from pathlib import Path

from .database import Database, is_temporal_type
from .errors import SchemaError
from .models import ColumnInfo, ForeignKeyRef, TableInfo


def list_tables(db: Database) -> list[str]:
    if db.dialect == "sqlite":
        rows = db.query(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [r["name"] for r in rows]
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        rows = db.query(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_type = 'BASE TABLE' "
            "AND table_schema NOT IN ('pg_catalog', 'information_schema') "
            "ORDER BY table_name"
        )
        return [r["name"] for r in rows]
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        rows = db.query(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_type = 'BASE TABLE' AND table_schema = DATABASE() "
            "ORDER BY table_name"
        )
        return [r["name"] for r in rows]
    rows = db.query(  # pragma: no cover - needs SQL Server
        "SELECT s.name + '.' + t.name AS name "
        "FROM sys.tables t JOIN sys.schemas s ON t.schema_id = s.schema_id "
        "ORDER BY name"
    )
    return [r["name"] for r in rows]


def list_foreign_keys(db: Database) -> list[ForeignKeyRef]:
    """Return every foreign key in the database, normalized across dialects.

    Table names in the result match whatever convention ``list_tables`` uses
    for this dialect (bare name, or ``schema.table`` for SQL Server), so
    callers can join a ``ForeignKeyRef`` against ``TableInfo.name`` /
    ``ArchiveCandidate.name`` directly. Nothing here is specific to any one
    database's schema -- it reads the engine's own catalog, so it works
    unchanged against any database on a given backend.
    """
    if db.dialect == "sqlite":
        refs: list[ForeignKeyRef] = []
        for table in [r["name"] for r in db.query(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]:
            for row in db.query(f"PRAGMA foreign_key_list({db.qualify(table)})"):
                refs.append(
                    ForeignKeyRef(
                        child_table=table,
                        child_column=row["from"],
                        parent_table=row["table"],
                        parent_column=row["to"],
                    )
                )
        return refs
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        rows = db.query(
            "SELECT tc.table_name AS child_table, kcu.column_name AS child_column, "
            "ccu.table_name AS parent_table, ccu.column_name AS parent_column "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "  ON tc.constraint_name = kcu.constraint_name "
            " AND tc.table_schema = kcu.table_schema "
            "JOIN information_schema.constraint_column_usage ccu "
            "  ON tc.constraint_name = ccu.constraint_name "
            " AND tc.table_schema = ccu.table_schema "
            "WHERE tc.constraint_type = 'FOREIGN KEY' "
            "AND tc.table_schema NOT IN ('pg_catalog', 'information_schema')"
        )
        return [
            ForeignKeyRef(r["child_table"], r["child_column"], r["parent_table"], r["parent_column"])
            for r in rows
        ]
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        rows = db.query(
            "SELECT table_name AS child_table, column_name AS child_column, "
            "referenced_table_name AS parent_table, referenced_column_name AS parent_column "
            "FROM information_schema.key_column_usage "
            "WHERE table_schema = DATABASE() AND referenced_table_name IS NOT NULL"
        )
        return [
            ForeignKeyRef(r["child_table"], r["child_column"], r["parent_table"], r["parent_column"])
            for r in rows
        ]
    rows = db.query(  # pragma: no cover - needs SQL Server
        "SELECT cs.name + '.' + ct.name AS child_table, cc.name AS child_column, "
        "ps.name + '.' + pt.name AS parent_table, pc.name AS parent_column "
        "FROM sys.foreign_keys fk "
        "JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id "
        "JOIN sys.tables ct ON fk.parent_object_id = ct.object_id "
        "JOIN sys.schemas cs ON ct.schema_id = cs.schema_id "
        "JOIN sys.columns cc ON cc.object_id = ct.object_id AND cc.column_id = fkc.parent_column_id "
        "JOIN sys.tables pt ON fk.referenced_object_id = pt.object_id "
        "JOIN sys.schemas ps ON pt.schema_id = ps.schema_id "
        "JOIN sys.columns pc ON pc.object_id = pt.object_id AND pc.column_id = fkc.referenced_column_id"
    )
    return [
        ForeignKeyRef(r["child_table"], r["child_column"], r["parent_table"], r["parent_column"])
        for r in rows
    ]


def _row_count(db: Database, table: str) -> int:
    quoted = db.qualify(table)
    return int(db.query(f"SELECT COUNT(*) AS c FROM {quoted}")[0]["c"])


def describe_table(db: Database, table: str) -> TableInfo:
    """Return the table's columns and row count, or raise if it is missing."""
    if db.dialect == "sqlite":
        info = db.query(f"PRAGMA table_info({db.qualify(table)})")
        if not info:
            raise SchemaError(
                f"Table {table!r} was not found in the demo database. "
                f"Run 'demo-init' first, or check the table name."
            )
        columns = [
            ColumnInfo(
                name=row["name"],
                data_type=row["type"] or "",
                nullable=(row["notnull"] == 0),
                is_temporal=is_temporal_type(row["type"] or ""),
            )
            for row in info
        ]
    elif db.dialect in ("postgresql", "mysql"):  # pragma: no cover - needs a live server
        parts = table.split(".")
        table_name = parts[-1]
        if db.dialect == "postgresql":
            schema_clause = "table_schema NOT IN ('pg_catalog', 'information_schema')"
        else:
            schema_clause = "table_schema = DATABASE()"
        info = db.query(
            "SELECT column_name AS name, data_type AS type, is_nullable AS is_nullable "
            "FROM information_schema.columns "
            f"WHERE table_name = ? AND {schema_clause} "
            "ORDER BY ordinal_position",
            (table_name,),
        )
        if not info:
            raise SchemaError(f"Table {table!r} was not found on the {db.dialect} database.")
        columns = [
            ColumnInfo(
                name=row["name"],
                data_type=row["type"] or "",
                nullable=str(row["is_nullable"]).upper() == "YES",
                is_temporal=is_temporal_type(row["type"] or ""),
            )
            for row in info
        ]
    else:  # pragma: no cover - needs SQL Server
        parts = table.split(".")
        schema_name, table_name = (parts[0], parts[1]) if len(parts) == 2 else ("dbo", parts[0])
        info = db.query(
            "SELECT c.name AS name, ty.name AS type, c.is_nullable AS is_nullable "
            "FROM sys.columns c "
            "JOIN sys.types ty ON c.user_type_id = ty.user_type_id "
            "JOIN sys.tables t ON c.object_id = t.object_id "
            "JOIN sys.schemas s ON t.schema_id = s.schema_id "
            "WHERE s.name = ? AND t.name = ? ORDER BY c.column_id",
            (schema_name, table_name),
        )
        if not info:
            raise SchemaError(f"Table {table!r} was not found on the SQL Server database.")
        columns = [
            ColumnInfo(
                name=row["name"],
                data_type=row["type"] or "",
                nullable=bool(row["is_nullable"]),
                is_temporal=is_temporal_type(row["type"] or ""),
            )
            for row in info
        ]

    return TableInfo(name=table, columns=columns, row_count=_row_count(db, table))


def _database_name(db: Database) -> str:
    """The live database/catalog name, read from the engine itself."""
    if db.dialect == "sqlite":
        rows = db.query("PRAGMA database_list")
        file_path = rows[0]["file"] if rows else ""
        return Path(file_path).stem if file_path else "(in-memory)"
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        return str(db.query("SELECT current_database() AS name")[0]["name"])
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        return str(db.query("SELECT DATABASE() AS name")[0]["name"])
    return str(db.query("SELECT DB_NAME() AS name")[0]["name"])  # pragma: no cover - SQL Server


def _database_size_bytes(db: Database) -> int:
    """The database's actual on-disk size in bytes, read from the engine itself."""
    if db.dialect == "sqlite":
        page_count = int(db.query("PRAGMA page_count")[0]["page_count"])
        page_size = int(db.query("PRAGMA page_size")[0]["page_size"])
        return page_count * page_size
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        row = db.query("SELECT pg_database_size(current_database()) AS size")[0]
        return int(row["size"] or 0)
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        row = db.query(
            "SELECT COALESCE(SUM(data_length + index_length), 0) AS size "
            "FROM information_schema.tables WHERE table_schema = DATABASE()"
        )[0]
        return int(row["size"] or 0)
    row = db.query(  # pragma: no cover - needs SQL Server
        "SELECT SUM(CAST(size AS BIGINT)) * 8 * 1024 AS size "
        "FROM sys.master_files WHERE database_id = DB_ID()"
    )[0]
    return int(row["size"] or 0)


def _sqlserver_only_metadata(db: Database) -> dict[str, object]:
    """Creation date, compatibility level, and recovery model.

    These concepts only exist on SQL Server -- SQLite, PostgreSQL, and MySQL
    have no equivalent, so rather than pad the summary with placeholder "N/A"
    values on every other backend, these keys are simply omitted there.
    """
    rows = db.query(  # pragma: no cover - needs SQL Server
        "SELECT create_date, compatibility_level, recovery_model_desc "
        "FROM sys.databases WHERE name = DB_NAME()"
    )
    if not rows:  # pragma: no cover - defensive
        return {}
    row = rows[0]
    return {
        "creation_date": str(row["create_date"]),
        "compatibility_level": row["compatibility_level"],
        "recovery_model": row["recovery_model_desc"],
    }


def _storage_breakdown(db: Database) -> dict[str, object]:
    """Allocated/reserved/used/free space, and per-file growth limits.

    This is the same information ``sp_spaceused`` + ``sys.database_files``
    gives on SQL Server -- how much space is actually allocated to the
    database's files, how much of that is in use, how much room is left
    before a file has to grow, and whether it's still *allowed* to grow (a
    file sitting at its configured max size is the thing that actually causes
    "database full" failures, even while the server's disk still has room).
    Equivalent, best-effort figures are provided for the other backends;
    SQLite in particular has no separate data/log-file concept, so its
    breakdown is necessarily simpler.
    """
    if db.dialect == "sqlite":
        page_count = int(db.query("PRAGMA page_count")[0]["page_count"])
        page_size = int(db.query("PRAGMA page_size")[0]["page_size"])
        freelist = int(db.query("PRAGMA freelist_count")[0]["freelist_count"])
        total = page_count * page_size
        free = freelist * page_size
        return {
            "storage_allocated_bytes": total,
            "storage_used_bytes": total - free,
            "storage_free_bytes": free,
        }
    if db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        row = db.query(
            "SELECT pg_database_size(current_database()) AS total, "
            "pg_tablespace_location((SELECT dattablespace FROM pg_database "
            "WHERE datname = current_database())) AS tablespace_path"
        )[0]
        total = int(row["total"] or 0)
        # Postgres data files grow on demand up to the filesystem's own free
        # space -- there's no separate "allocated vs used" split to report
        # the way SQL Server's fixed-size files have, so used == allocated
        # here and the real ceiling is server disk space (reported below).
        return {"storage_allocated_bytes": total, "storage_used_bytes": total, "storage_free_bytes": 0}
    if db.dialect == "mysql":  # pragma: no cover - needs MySQL
        row = db.query(
            "SELECT COALESCE(SUM(data_length + index_length), 0) AS used, "
            "COALESCE(SUM(data_free), 0) AS free "
            "FROM information_schema.tables WHERE table_schema = DATABASE()"
        )[0]
        used, free = int(row["used"] or 0), int(row["free"] or 0)
        return {
            "storage_allocated_bytes": used + free,
            "storage_used_bytes": used,
            "storage_free_bytes": free,
        }
    # SQL Server -- mirrors sp_spaceused / sys.database_files exactly.
    rows = db.query(  # pragma: no cover - needs SQL Server
        "SELECT type_desc, "
        "SUM(CAST(size AS BIGINT)) * 8 * 1024 AS allocated_bytes, "
        "SUM(CASE WHEN max_size = -1 THEN NULL ELSE CAST(max_size AS BIGINT) END) * 8 * 1024 AS max_bytes, "
        "SUM(CASE WHEN is_percent_growth = 1 THEN NULL ELSE CAST(growth AS BIGINT) END) * 8 * 1024 AS growth_bytes, "
        "MAX(CASE WHEN is_percent_growth = 1 THEN growth ELSE NULL END) AS growth_percent "
        "FROM sys.database_files GROUP BY type_desc"
    )
    by_type = {r["type_desc"]: r for r in rows}
    data_row = by_type.get("ROWS", {})
    log_row = by_type.get("LOG", {})

    space = db.query(  # pragma: no cover - needs SQL Server
        "SELECT SUM(CAST(FILEPROPERTY(name, 'SpaceUsed') AS BIGINT)) * 8 * 1024 AS used_bytes "
        "FROM sys.database_files WHERE type_desc = 'ROWS'"
    )[0]
    data_allocated = int(data_row.get("allocated_bytes") or 0)
    data_used = int(space["used_bytes"] or 0)
    log_allocated = int(log_row.get("allocated_bytes") or 0)

    def _growable(row: dict) -> bool | None:
        max_bytes = row.get("max_bytes")
        if max_bytes is None and row.get("growth_percent") is None and row.get("growth_bytes") is None:
            return None  # unknown / no growth info available
        allocated = int(row.get("allocated_bytes") or 0)
        return max_bytes is None or int(max_bytes) > allocated

    return {
        "storage_allocated_bytes": data_allocated + log_allocated,
        "storage_used_bytes": data_used,
        "storage_free_bytes": data_allocated - data_used,
        "data_file_allocated_bytes": data_allocated,
        "data_file_max_bytes": data_row.get("max_bytes"),
        "data_file_can_grow": _growable(data_row),
        "log_file_allocated_bytes": log_allocated,
        "log_file_max_bytes": log_row.get("max_bytes"),
        "log_file_can_grow": _growable(log_row),
    }


def _server_disk_bytes(path: str = ".") -> dict[str, object] | None:
    """Total/used/free bytes on the filesystem hosting *path*.

    This is the machine's own disk -- the ceiling underneath everything else
    in the storage breakdown. Best-effort: on a remote database server (SQL
    Server, Postgres, MySQL accessed over the network) this reports the app
    server's disk, not the database server's, since there's no portable way
    to ask a remote engine for its host's filesystem stats. It's included
    anyway because for a locally-hosted or same-box setup it's exactly what
    you want, and where it's not applicable it's simply omitted.
    """
    try:
        usage = shutil.disk_usage(path)
    except OSError:  # pragma: no cover - defensive
        return None
    return {
        "server_disk_total_bytes": usage.total,
        "server_disk_used_bytes": usage.total - usage.free,
        "server_disk_free_bytes": usage.free,
    }


def inspect_database(db: Database) -> dict[str, object]:
    """Return a compact summary of database capacity and shape."""
    tables = [describe_table(db, table) for table in list_tables(db)]
    total_rows = sum(table.row_count for table in tables)
    table_sizes = [(table.name, table.row_count) for table in tables]
    largest = max(table_sizes, key=lambda item: item[1], default=("(none)", 0))
    smallest = min(table_sizes, key=lambda item: item[1], default=("(none)", 0))

    if db.dialect == "sqlite":
        view_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type = 'view'"
            )[0]["c"]
        )
        proc_count = 0
        index_count = sum(
            len(db.query(f"PRAGMA index_list({db.quote_ident(table.name)})"))
            for table in tables
        )
    elif db.dialect == "postgresql":  # pragma: no cover - needs PostgreSQL
        view_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM pg_views "
                "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
            )[0]["c"]
        )
        proc_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM pg_proc p "
                "JOIN pg_namespace n ON p.pronamespace = n.oid "
                "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
            )[0]["c"]
        )
        index_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM pg_indexes "
                "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
            )[0]["c"]
        )
    elif db.dialect == "mysql":  # pragma: no cover - needs MySQL
        view_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM information_schema.views "
                "WHERE table_schema = DATABASE()"
            )[0]["c"]
        )
        proc_count = int(
            db.query(
                "SELECT COUNT(*) AS c FROM information_schema.routines "
                "WHERE routine_schema = DATABASE()"
            )[0]["c"]
        )
        index_count = int(
            db.query(
                "SELECT COUNT(DISTINCT index_name) AS c FROM information_schema.statistics "
                "WHERE table_schema = DATABASE()"
            )[0]["c"]
        )
    else:  # pragma: no cover - needs SQL Server
        view_count = int(db.query("SELECT COUNT(*) AS c FROM sys.views")[0]["c"])
        proc_count = int(db.query("SELECT COUNT(*) AS c FROM sys.procedures")[0]["c"])
        index_count = int(db.query("SELECT COUNT(*) AS c FROM sys.indexes WHERE object_id > 0")[0]["c"])

    summary: dict[str, object] = {
        "database_name": _database_name(db),
        "database_size_bytes": _database_size_bytes(db),
        "table_count": len(tables),
        "view_count": view_count,
        "proc_count": proc_count,
        "index_count": index_count,
        "total_rows": total_rows,
        "largest_table": largest[0],
        "largest_table_rows": largest[1],
        "smallest_table": smallest[0],
        "smallest_table_rows": smallest[1],
    }
    if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
        summary.update(_sqlserver_only_metadata(db))
    summary.update(_storage_breakdown(db))
    server_disk = _server_disk_bytes()
    if server_disk is not None:
        summary.update(server_disk)
    return summary


def inspect_database_details(db: Database) -> list[dict[str, object]]:
    """Return a detailed, table-oriented inspection payload for reporting."""
    details = []
    for table_name in list_tables(db):
        table = describe_table(db, table_name)
        details.append(
            {
                "name": table.name,
                "row_count": table.row_count,
                "columns": [
                    {
                        "name": column.name,
                        "data_type": column.data_type,
                        "nullable": column.nullable,
                        "is_temporal": column.is_temporal,
                    }
                    for column in table.columns
                ],
            }
        )
    return details
