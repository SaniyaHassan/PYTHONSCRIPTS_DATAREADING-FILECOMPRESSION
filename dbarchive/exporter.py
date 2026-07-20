"""Streaming query-to-CSV export.

Rows are streamed to disk one at a time via the database's query_stream(),
never materialized in memory as a whole, and the writer stops early once an
optional byte budget is hit, so an export of a huge table -- even one with
tens of millions of matching rows -- stays bounded in both memory and file
size.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Sequence

from .database import Database


def rows_to_csv(
    db: Database,
    table: str,
    order_column: str | None,
    where: str | None,
    params: Sequence,
    out_path: Path,
    size_limit_bytes: int | None = None,
) -> tuple[int, int]:
    """Write matching rows of *table* to *out_path* as CSV.

    ``where`` is a caller-built clause using ``?`` params. The header comes
    from the first streamed row's own keys. Returns ``(row_count, bytes)``.

    *order_column* is accepted for backward compatibility but deliberately
    NOT used to add an ``ORDER BY`` to the export query. Sorting the *entire*
    matching set has no benefit here -- nothing downstream (the CSV, the
    archive catalog, or ``restorer.py``) depends on row order -- but it does
    force the database to materialize and sort every matching row up front.
    Against a many-million-row table with no index that already covers that
    order, that sort has to spill to disk (SQL Server's tempdb, Postgres'
    work_mem overflow, etc.), which is exactly what can exhaust the server's
    temp storage on a large archival run. Streaming unordered rows avoids
    that entirely, and is just as correct for archival purposes.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    quoted_table = db.qualify(table)
    sql = f"SELECT * FROM {quoted_table}"
    if where:
        sql += f" WHERE {where}"

    row_count = 0
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = None
        header: list[str] = []
        for row in db.query_stream(sql, tuple(params)):
            if writer is None:
                header = list(row.keys())
                writer = csv.writer(handle)
                writer.writerow(header)
            writer.writerow([row[col] for col in header])
            row_count += 1
            if size_limit_bytes is not None and handle.tell() >= size_limit_bytes:
                break
    return row_count, out_path.stat().st_size


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    """Read a CSV back into a header and rows (used by the restorer)."""
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        return header, [row for row in reader]
