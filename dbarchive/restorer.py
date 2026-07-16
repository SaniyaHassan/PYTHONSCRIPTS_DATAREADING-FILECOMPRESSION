"""Restore an archive in one of four modes, always checksum-gated.

Before a single byte is written back, the gzip file's checksum is recompared to
the value recorded at archive time. A mismatch marks the catalog row CORRUPTED
and aborts — a damaged archive can never be replayed into a live table.

Modes, from least to most invasive:
- ``verify``      : recompute the checksum only; no writes.
- ``csv``         : decompress into the exports directory.
- ``temp-table``  : load the rows into a fresh ``<source>_restore_<batch>`` table.
- ``database``    : load the rows back into the source table.

The two metadata columns the archive CSV never actually carries here are
tolerated defensively: any column not present on the target table is dropped
before insert, so a restore adapts to schema drift instead of crashing.

Beyond the single-batch path there are three bulk entry points, and the
difference between the first two is which clock they read:

- ``restore_by_data_date`` : the data's own clock. Finds the batches whose
  source rows span a given day (``start_ts``/``end_ts``) and replays only that
  day's rows, filtered on each batch's own ``archive_column``.
- ``restore_before_date``  : the archive's clock. Every batch *written* before a
  cutoff, restored whole.
- ``restore_all``          : every ACTIVE batch, restored whole.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import catalog
from .compressor import decompress
from .config import Config
from .database import Database
from .errors import ArchiveError, IntegrityError, RestoreError
from .exporter import read_csv
from .inspector import describe_table
from .logger import get_logger
from .models import ArchiveRecord, RestoreResult, now_iso
from .utils import sha256_file

log = get_logger()

_MODES = ("verify", "csv", "temp-table", "database")


def verify(rec: ArchiveRecord) -> bool:
    path = Path(rec.path)
    if not path.exists():
        return False
    return sha256_file(path) == rec.checksum


def _confined_path(base: Path, name: str) -> Path:
    """Resolve *name* under *base*, refusing anything that escapes the directory."""
    base = base.resolve()
    target = (base / name).resolve()
    if base != target and base not in target.parents:
        raise RestoreError(f"Refusing to write outside {base}: {name!r}")
    return target


def _load_rows(rec: ArchiveRecord) -> tuple[list[str], list[list[str]], Path]:
    tmp = Path(rec.path).with_suffix(".restore.csv")
    decompress(Path(rec.path), tmp)
    header, rows = read_csv(tmp)
    return header, rows, tmp


def _coerce_datetime(value: str) -> datetime | None:
    text = str(value).strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None


def _matches_created_date(row_value: str | None, created_date: str) -> bool:
    if not created_date:
        return True
    if row_value is None:
        return False

    row_text = str(row_value).strip()
    target_text = str(created_date).strip()
    if not row_text or not target_text:
        return False

    row_dt = _coerce_datetime(row_text)
    target_dt = _coerce_datetime(target_text)
    if row_dt is None or target_dt is None:
        return row_text == target_text

    if len(target_text) <= 10:
        return row_dt.date() == target_dt.date()
    return row_dt == target_dt


def _date_column_for(rec: ArchiveRecord, header: list[str]) -> str:
    """The archive's own date column, or the best inference for a legacy batch.

    ``archive_column`` is recorded at archive time and is authoritative. Batches
    written before that column existed carry NULL, so fall back to the archive's
    CSV header: prefer a literal ``created_date``, else the sole date-ish column.
    Ambiguity is an error rather than a guess — restoring the wrong column's rows
    is worse than refusing.
    """
    if rec.archive_column:
        return rec.archive_column

    lowered = [name.lower() for name in header]
    if "created_date" in lowered:
        return header[lowered.index("created_date")]

    dateish = [
        name for name in header
        if any(hint in name.lower() for hint in ("date", "time", "_at", "_ts"))
    ]
    if len(dateish) == 1:
        return dateish[0]
    raise RestoreError(
        f"Archive {rec.filename} predates date-aware restore and its date column cannot be "
        f"inferred from the header ({', '.join(header) or 'empty'}). "
        f"Restore it by batch id without a date instead."
    )


def _filter_rows_by_date(
    rec: ArchiveRecord, header: list[str], rows: list[list[str]], data_date: str | None
) -> tuple[list[str], list[list[str]]]:
    """Keep only the rows whose archive date column falls on *data_date*."""
    if not data_date:
        return header, rows

    column = _date_column_for(rec, header)
    try:
        idx = next(i for i, name in enumerate(header) if name.lower() == column.lower())
    except StopIteration as exc:
        raise RestoreError(
            f"Cannot filter restore by date: archive {rec.filename} has no {column!r} column."
        ) from exc

    filtered = [
        row for row in rows
        if _matches_created_date(row[idx] if idx < len(row) else None, data_date)
    ]
    return header, filtered


def _decode_cell(value: str, is_binary: bool):
    """Reverse ``exporter._cell``'s hex encoding for a binary target column.

    Non-matching or malformed values are passed through unchanged rather than
    raising, so a legacy archive written before hex-encoding existed (or a
    column whose binary-ness the driver reports inconsistently) degrades to
    the old, best-effort behavior instead of failing the whole batch.
    """
    if is_binary and isinstance(value, str) and value.startswith("\\x"):
        try:
            return bytes.fromhex(value[2:])
        except ValueError:
            return value
    return value


def _insert_into(
    db: Database,
    table: str,
    target_cols: list[str],
    header: list[str],
    rows: list[list[str]],
    source: object | None = None,
) -> int:
    keep = [i for i, name in enumerate(header) if name in set(target_cols)]
    cols = [header[i] for i in keep]
    quoted = db.quote_ident(table)
    col_sql = ", ".join(db.quote_ident(c) for c in cols)
    placeholders = ", ".join(["?"] * len(cols))
    is_binary = [
        bool(source and source.get(c) and source.get(c).is_binary) for c in cols
    ]
    payload = [
        [_decode_cell(row[i], is_binary[j]) for j, i in enumerate(keep)]
        for row in rows
    ]
    if payload:
        db.executemany(
            f"INSERT INTO {quoted} ({col_sql}) VALUES ({placeholders})", payload
        )
    return len(payload)


def restore(db: Database, cfg: Config, batch_id: str, mode: str, *, created_date: str | None = None) -> RestoreResult:
    if mode not in _MODES:
        raise RestoreError(f"Unknown restore mode {mode!r}. Use one of: {', '.join(_MODES)}.")

    rec = catalog.get_by_batch_id(db, cfg, batch_id)
    if rec is None:
        raise RestoreError(f"No archive found with batch id {batch_id!r}.")

    if not Path(rec.path).exists():
        catalog.update_status(db, cfg, batch_id, "DELETED", notes="Archive file missing")
        raise RestoreError(f"Archive file is missing: {rec.path}")

    if not verify(rec):
        catalog.update_status(db, cfg, batch_id, "CORRUPTED", notes="Checksum mismatch")
        raise IntegrityError(
            f"Archive {rec.filename} failed its checksum — the file is corrupted. "
            f"Marked CORRUPTED; not restoring."
        )

    if mode == "verify":
        return RestoreResult(mode=mode, status="verified", rows=rec.rows,
                             detail="Checksum matches the value recorded at archive time.")

    if mode == "csv":
        out = _confined_path(cfg.get_path("exports_location"), f"{rec.batch_id}.csv")
        decompress(Path(rec.path), out)
        log.info("Restored %s to CSV at %s", rec.filename, out)
        return RestoreResult(mode=mode, status="restored-csv", rows=rec.rows,
                             detail=f"Wrote {out}")

    header, rows, tmp = _load_rows(rec)
    header, rows = _filter_rows_by_date(rec, header, rows, created_date)
    try:
        if mode == "temp-table":
            source = describe_table(db, rec.source_table)
            temp_table = f"{rec.source_table.split('.')[-1]}_restore_{rec.batch_id[-8:]}"
            db.execute(f"DROP TABLE IF EXISTS {db.quote_ident(temp_table)}")
            if db.dialect == "sqlserver":  # pragma: no cover - needs SQL Server
                db.execute(
                    f"SELECT * INTO {db.quote_ident(temp_table)} "
                    f"FROM {db.qualify(rec.source_table)} WHERE 1 = 0"
                )
            else:
                # CREATE TABLE ... AS SELECT is valid on SQLite, PostgreSQL, and MySQL.
                db.execute(
                    f"CREATE TABLE {db.quote_ident(temp_table)} AS "
                    f"SELECT * FROM {db.qualify(rec.source_table)} WHERE 1 = 0"
                )
            inserted = _insert_into(db, temp_table, source.column_names, header, rows, source)
            db.commit()
            catalog.update_status(db, cfg, batch_id, "RESTORED",
                                  notes=f"Restored to {temp_table} at {now_iso()}")
            detail = f"Loaded {inserted} rows into {temp_table}."
            if created_date:
                detail += f" (filtered to created_date={created_date})"
            return RestoreResult(mode=mode, status="restored", rows=inserted,
                                 detail=detail)

        # mode == "database"
        source = describe_table(db, rec.source_table)
        inserted = _insert_into(db, rec.source_table, source.column_names, header, rows, source)
        db.commit()
        catalog.update_status(db, cfg, batch_id, "RESTORED",
                              notes=f"Restored into source at {now_iso()}")
        detail = f"Loaded {inserted} rows into {rec.source_table}."
        if created_date:
            detail += f" (filtered to created_date={created_date})"
        return RestoreResult(mode=mode, status="restored", rows=inserted,
                             detail=detail)
    finally:
        tmp.unlink(missing_ok=True)


def _restore_each(
    db: Database,
    cfg: Config,
    records: list[ArchiveRecord],
    mode: str,
    *,
    created_date: str | None = None,
) -> list[tuple[str, RestoreResult | None, str | None]]:
    """Run the checksum-gated ``restore()`` over *records*, one batch at a time.

    The safety check is never weakened for a bulk path. Mirrors archiver's
    philosophy: one bad batch never stops the run. Returns a
    ``(batch_id, RestoreResult | None, error_message | None)`` triple per batch
    so the caller can print a full summary instead of aborting on the first
    failure.
    """
    results: list[tuple[str, RestoreResult | None, str | None]] = []
    for rec in records:
        try:
            result = restore(db, cfg, rec.batch_id, mode, created_date=created_date)
            results.append((rec.batch_id, result, None))
        except ArchiveError as exc:
            log.error("Bulk restore: batch %s failed: %s", rec.batch_id, exc.message)
            results.append((rec.batch_id, None, exc.message))
    return results


def restore_before_date(
    db: Database,
    cfg: Config,
    cutoff_date: str,
    mode: str,
    *,
    source_table: str | None = None,
) -> list[tuple[str, RestoreResult | None, str | None]]:
    """Restore every ACTIVE archive *written* before *cutoff_date*.

    This is an archive-time cutoff: it selects on ``created_at`` (when the
    archive file was produced). To select on when the data itself was created in
    the source database, use ``restore_by_data_date``.
    """
    filters: dict = {"status": "ACTIVE"}
    if source_table:
        filters["source_table"] = source_table
    records = catalog.query_catalog(db, cfg, filters)

    cutoff = str(cutoff_date).strip()
    matched = [rec for rec in records if str(rec.created_at) < cutoff]
    return _restore_each(db, cfg, matched, mode)


def restore_by_data_date(
    db: Database,
    cfg: Config,
    data_date: str,
    mode: str,
    *,
    source_table: str | None = None,
) -> list[tuple[str, RestoreResult | None, str | None]]:
    """Restore the data that was in the source database on *data_date*.

    Two steps, both keyed off the source rows' own timestamps rather than the
    archive's write time:

    1. Find the batches whose archived data spans that day, via the
       ``start_ts``/``end_ts`` recorded at archive time.
    2. Within each, replay only the rows falling on that day, read off that
       batch's own ``archive_column``.

    So a batch that merely *contains* the day contributes just that day's rows,
    and a table archived on a different date column is still filtered correctly.
    """
    day = str(data_date).strip()
    if not day:
        raise RestoreError("A date is required to restore by data date (YYYY-MM-DD).")

    matched = catalog.find_by_data_date(db, cfg, day)
    if source_table:
        matched = [rec for rec in matched if rec.source_table == source_table]
    return _restore_each(db, cfg, matched, mode, created_date=day)


def restore_all(
    db: Database,
    cfg: Config,
    mode: str,
    *,
    source_table: str | None = None,
) -> list[tuple[str, RestoreResult | None, str | None]]:
    """Restore every ACTIVE archive, whole — no date filter of any kind.

    Batches already RESTORED, CORRUPTED, or DELETED are left alone: replaying a
    restored batch would duplicate its rows, and a corrupted one cannot pass the
    checksum gate anyway.
    """
    filters: dict = {"status": "ACTIVE"}
    if source_table:
        filters["source_table"] = source_table
    return _restore_each(db, cfg, catalog.query_catalog(db, cfg, filters), mode)
