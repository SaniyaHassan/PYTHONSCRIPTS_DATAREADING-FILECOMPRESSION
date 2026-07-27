"""Coverage for the multi-backend additions: quoting, placeholder translation,
DDL text per dialect, make_database driver-hint errors, and _table_exists SQL."""

import pytest

from dbarchive import catalog
from dbarchive.config import Config
from dbarchive.database import (
    Database,
    make_database,
    translate_placeholders,
)
from dbarchive.errors import DatabaseError


class _FakeDB(Database):
    """A dialect-only stand-in — enough to exercise quoting and DDL text."""

    def __init__(self, dialect: str) -> None:
        self.dialect = dialect

    def query(self, sql, params=()):  # pragma: no cover - not used
        return []

    def query_stream(self, sql, params=(), batch_size=2000):  # pragma: no cover - not used
        return iter(())

    def execute(self, sql, params=()):  # pragma: no cover - not used
        return 0

    def executemany(self, sql, seq):  # pragma: no cover - not used
        return 0

    def begin(self):  # pragma: no cover
        pass

    def commit(self):  # pragma: no cover
        pass

    def rollback(self):  # pragma: no cover
        pass

    def close(self):  # pragma: no cover
        pass


@pytest.mark.parametrize(
    "dialect, expected",
    [
        ("sqlserver", "[col]"),
        ("mysql", "`col`"),
        ("postgresql", '"col"'),
        ("sqlite", '"col"'),
    ],
)
def test_quote_ident_per_dialect(dialect, expected):
    assert _FakeDB(dialect).quote_ident("col") == expected


def test_translate_placeholders_basic():
    assert translate_placeholders("SELECT * FROM t WHERE a = ? AND b = ?") == (
        "SELECT * FROM t WHERE a = %s AND b = %s"
    )


def test_translate_placeholders_escapes_percent():
    # Pre-existing % must be doubled so drivers don't read it as a format spec.
    assert translate_placeholders("WHERE name LIKE '%x%' AND a = ?") == (
        "WHERE name LIKE '%%x%%' AND a = %s"
    )


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_make_database_missing_driver_hint(backend):
    """When the driver isn't installed, make_database gives the pip hint, not a trace."""
    pytest.importorskip  # keep import available even if unused
    driver_module = {"postgresql": "psycopg2", "mysql": "pymysql"}[backend]
    try:
        __import__(driver_module)
        pytest.skip(f"{driver_module} is installed; can't test the missing-driver path")
    except ImportError:
        pass

    cfg = Config.from_defaults({"backend": backend})
    with pytest.raises(DatabaseError) as exc:
        make_database(cfg)
    hint = "psycopg2-binary" if backend == "postgresql" else "pymysql"
    assert hint in str(exc.value)


@pytest.mark.parametrize("dialect", ["sqlserver", "postgresql", "mysql", "sqlite"])
def test_catalog_ddl_text_per_dialect(dialect):
    db = _FakeDB(dialect)
    for ddl_fn in (catalog._catalog_ddl, catalog._logs_ddl, catalog._history_ddl):
        sql = ddl_fn(db, "archive_catalog")
        assert "CREATE TABLE" in sql
        assert "batch_id" in sql
    # Autoincrement PK syntax should match the dialect.
    logs = catalog._logs_ddl(db, "compression_logs")
    if dialect == "postgresql":
        assert "GENERATED ALWAYS AS IDENTITY" in logs
    elif dialect == "mysql":
        assert "AUTO_INCREMENT" in logs
    elif dialect == "sqlserver":
        assert "IDENTITY(1,1)" in logs
    else:
        assert "AUTOINCREMENT" in logs


@pytest.mark.parametrize(
    "dialect, needle",
    [
        ("sqlite", "sqlite_master"),
        ("postgresql", "information_schema.tables"),
        ("mysql", "DATABASE()"),
        ("sqlserver", "sys.tables"),
    ],
)
def test_table_exists_sql_per_dialect(dialect, needle):
    captured = {}

    class Cap(_FakeDB):
        def query(self, sql, params=()):
            captured["sql"] = sql
            return []

    catalog._table_exists(Cap(dialect), "archive_catalog")
    assert needle in captured["sql"]
