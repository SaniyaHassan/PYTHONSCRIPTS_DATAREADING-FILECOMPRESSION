# Database Archival Service — User Manual

A command-line tool for archiving, compressing, and restoring old rows from a
database. It works against SQL Server, PostgreSQL, MySQL, or SQLite, and ships
with a demo SQLite mode that needs no setup.

---

## 1. What it does

On a schedule you choose, the tool:

1. Scans every table in the database and picks the best "record age" column
   for each one (a real creation/update timestamp — never a name/ID column
   that merely looks date-like).
2. Finds rows older than a threshold you set (e.g. 90 days).
3. Exports those rows to a compressed CSV (`.csv.gz`) file.
4. Optionally deletes the exported rows from the source table.
5. Records everything it did in a catalog inside the database itself, so it
   can be restored later.

It never guesses blindly — tables with no usable timestamp, no rows, or
still referenced by another table's foreign key are skipped or partially
excluded automatically, not force-processed.

---

## 2. Starting the app

```bash
python app.py
```

or explicitly:

```bash
python app.py --config sqlserver_config.json
python app.py --backend sqlite
python app.py --dry-run          # preview only, changes nothing
python app.py --verbose          # debug-level logging
```

If you don't pass `--config` or `--backend`, the app asks you interactively
which database engine to connect to and prompts for connection details.

With `--config`, it loads settings from that JSON file (see Section 8).

---

## 3. The main menu

```
==================================================
DATABASE ARCHIVAL SERVICE
==================================================
1. Database Summary Report
2. Detailed Database Report
3. Analyze Database for Archival
4. Export and Archive Database
5. View Archive History
6. Restore Archived Data
7. Configuration
8. Help
9. Exit
```

### 1 — Database Summary Report

A high-level snapshot: database name, total size, table/view/procedure/index
counts, total row count, largest and smallest tables, and a full storage
breakdown:

- **Allocated / used / free space** inside the database's own files
- **Data file** and **log file** current size, configured maximum size, and
  whether each can still grow (a file already at its configured max is a
  common, silent cause of "database full" errors — even while the server's
  disk still has plenty of room)
- **Server disk** total/used/free (best-effort — see note in Section 8)

On SQL Server this also includes creation date, compatibility level, and
recovery model. Byte values print as both human-readable (`16.2 GB`) and raw
byte counts. A copy is saved to `reports/database_summary.json`.

### 2 — Detailed Database Report

Every table, its row count, and every column with its data type, nullability,
and whether the tool considers it a temporal (date/time) type. Saved to
`reports/database_details.json`.

### 3 — Analyze Database for Archival

Shows, for every table, whether it's `eligible` or `skipped` for archiving,
which column would be used as the record-age column, and why:

```
dbo.tblAlarmConfiguration: eligible -> UpdateTime | Chose 'UpdateTime' ...
dbo.archive_catalog: skipped -> n/a | Table is empty.
dbo.AuditLogs: skipped -> n/a | No timestamp column found for archival selection.
```

This is read-only — it changes nothing. Run it before Option 4 any time you
want to sanity-check what a real run would do, especially after schema
changes or after adding entries to `excluded_tables` (Section 8.3).

### 4 — Export and Archive Database

The actual archive run. You'll be asked:

```
Enter archive threshold in days: 90
Delete source rows after archive? [Y/n]:
```

- **Threshold in days** — rows older than this many days (measured on each
  table's chosen record-age column) are archived. Leave blank to use
  `default_threshold_days` from config.
- **Delete source rows?** — `Y` (default) exports *and* deletes the rows from
  the live table. `n` exports a copy but leaves the source table untouched
  (`keep_source`). This choice is recorded per-batch and matters a lot for
  Section 6 and Section 7's "MISSING file" warnings — see the note there.

For each table, the tool:
- Skips it entirely if it's empty, has no usable timestamp column, or is one
  of the app's own internal tables (`archive_catalog`, `archive_history`,
  `compression_logs`).
- Processes tables in **dependency order** — a table is only archived after
  every table holding a foreign key to it has had its turn, so within one run
  freeing up a "child" table's old rows can make its "parent" table's rows
  eligible too.
- **Never deletes a row that's still referenced by another table's foreign
  key**, even if it's past the age threshold. Those rows are automatically
  excluded from that batch and reported (`N excluded — still referenced by
  ...`); they become eligible naturally in a future run once the referencing
  rows are themselves archived.
- Refuses to start an export if free disk space at `archive_location` is
  below `min_free_disk_mb` (default 200 MB), failing that one table cleanly
  instead of crashing mid-write.
- Streams rows to the CSV rather than loading the whole result set into
  memory, so even a table with tens of millions of matching rows exports with
  bounded memory use and without forcing the database to sort the entire
  result set first.

At the end you get a summary of what was **Archived**, **Skipped** (with
reasons), and **Failed** (with the error, individually — one table failing
never stops the rest of the run). Saved to `reports/archive_run_summary.txt`.

### 5 — View Archive History

Lists every archive batch ever created: batch ID, source table, row count,
compressed size, status (`ACTIVE`, `RESTORED`, `CORRUPTED`, `DELETED`), and
creation time. If a listed archive's `.csv.gz` file is no longer present on
disk, that's flagged inline:

```
  File     : MISSING at /path/archive.csv.gz (no data lost -- source rows were kept in the table)
```
or, if source rows were deleted at archive time:
```
  File     : MISSING at /path/archive.csv.gz (DATA LOSS -- source rows were deleted and this was the only copy)
```

Saved to `reports/archive_history.txt`.

### 6 — Restore Archived Data

```
Restore Archived Data
  1) Restore one batch by Batch ID
  2) Restore the data that was in the database on a given date
  3) Restore all batches archived before a date
  4) Restore all archived files
```

All four then ask for a **restore mode**:

| Mode | What it does |
|---|---|
| `verify` (default) | Checks the archive's checksum against what was recorded at archive time. Nothing is written anywhere — use this to confirm a `.gz` file is intact before trusting it. |
| `csv` | Decompresses the archive to a plain `.csv` file under `exports_location`. Doesn't touch the database. |
| `temp-table` | Loads the archived rows into a **new** table named `<table>_restore_<batch suffix>`, leaving the original table alone. Good for inspecting restored data before deciding to merge it back. |
| `database` | Inserts the archived rows directly back into the original source table. |

Options 2–4 first list every batch that would be affected and ask you to
confirm (`Proceed to restore N batch(es)? [y/N]`) before touching anything.
Each batch is restored independently and reported as `[status] batch_id:
detail` or `[FAILED] batch_id: error` — one failure doesn't stop the rest.

Before restoring, every batch is checksum-verified automatically; a corrupted
archive is marked `CORRUPTED` and refused rather than silently restoring bad
data. A missing `.gz` file is marked `DELETED` and reported, rather than
crashing the whole batch run.

### 7 — Configuration

Prints the currently loaded configuration (password masked).

### 8 — Help

A one-line reminder of what the menu options do.

### 9 — Exit

---

## 4. A typical first run

1. `python app.py --config your_config.json`
2. Option **1** — confirm you're connected to the right database and see its
   size.
3. Option **3** — review what's eligible, and what would be skipped and why.
   If something eligible shouldn't ever be archived, add it to
   `excluded_tables` in config (Section 8.3) and re-run this step to confirm.
4. Option **4** with a generous threshold (e.g. 365 days) and **`n`** for
   "delete source rows" the first few times, so you can inspect the archived
   `.gz` files and confirm everything looks right with zero risk to your data.
5. Once confident, re-run Option 4 with `Y` to actually delete source rows on
   your normal schedule.

---

## 5. How the archive column is chosen

For each table, every column is scored on its name (`created_at` scores
higher than a vaguely date-like name) and whether it's an actual temporal
type. **A column must be a real date/time type to be chosen at all** — a
column named `CreatedById` that's really a GUID/foreign-key column is never
picked, even if its name looks like a strong match, because using it would
either be meaningless or fail outright against the database. If no column
qualifies, the table is skipped with an explanation rather than guessed at.

---

## 6. Restoring after a "file is missing" error

If Option 6 reports `Archive file is missing: ...`, check Option 5's history
listing first — it tells you immediately whether this is dangerous:

- **"no data lost — source rows were kept in the table"**: you ran Option 4
  with `n` (keep source rows) for that batch. The live data was never
  removed; you've only lost a redundant backup copy. No action needed unless
  you want that backup back.
- **"DATA LOSS — source rows were deleted and this was the only copy"**: the
  original rows *were* deleted at archive time, and the only remaining copy
  of that data is gone. There is no way to recover it through this app.

**Do not manually delete files from `archive_location`** to free disk space —
for any batch where source rows were deleted, that file is the only copy of
that data. If you're short on disk space, move older `.gz` files to
cheaper/larger storage instead of deleting them, or lower
`export_size_limit_mb` / archive more frequently so less accumulates between
runs.

---

## 7. Wiping the app's history and starting fresh

The app tracks its own history in three tables inside your database (see
Section 8.2 for their exact configured names): the catalog, a lighter audit
log, and per-batch compression stats. To reset entirely:

```sql
DROP TABLE IF EXISTS dbo.<catalog_table>;
DROP TABLE IF EXISTS dbo.<archive_history_table>;
DROP TABLE IF EXISTS dbo.<compression_logs_table>;
```

Run this directly against your database (SSMS, `sqlcmd`, `psql`, etc.) — the
app has no menu option for it, deliberately, since it's a destructive,
one-way action.

The next time you use the app, these three tables are recreated automatically,
empty. This does **not** touch any of your actual application tables or data
— only the app's own bookkeeping. It also does not delete any `.gz`/CSV files
already on disk; clear `archive_location` / `exports_location` separately if
you want those gone too.

**Double-check your actual configured table names before dropping anything**
— they're config values, not hardcoded, and if your config never set them
explicitly they default to lowercase names (`archive_catalog`,
`archive_history`, `compression_logs`), not the CamelCase names used in some
example configs.

---

## 8. Configuration file

A JSON file, loaded with `--config path/to/file.json`. Any key you omit falls
back to a built-in default.

### 8.1 Connection

```json
{
  "backend": "sqlserver",
  "driver": "ODBC Driver 17 for SQL Server",
  "server": "localhost,1433",
  "database": "your_database",
  "user": "sa",
  "password": "..."
}
```

`backend` is one of `demo`, `sqlite`, `sqlserver`, `postgresql`, `mysql`.
PostgreSQL/MySQL use `host`/`port` instead of `server`.

### 8.2 Behavior and storage locations

| Key | Default | Meaning |
|---|---|---|
| `default_threshold_days` | `30` | Used when you leave the threshold prompt blank in Option 4. |
| `export_size_limit_mb` | `100` | Caps a single export file's size; a table's export is split across multiple files if it would exceed this. |
| `archive_location` | `archives` | Where compressed `.csv.gz` archive files are written. |
| `exports_location` | `exports` | Where restore mode `csv` writes decompressed files. |
| `reports_location` | `reports` | Where every menu option saves its text/JSON output. |
| `log_dir` | `logs` | Application log files. |
| `compression_type` | `gzip` | Archive compression format. |
| `dry_run` | `false` | Preview mode — same as `--dry-run` on the command line. |
| `min_free_disk_mb` | `200` | Minimum free space required at `archive_location` before an export starts (Section 3, Option 4). |
| `archive_history_table` | `archive_history` | Table name for the audit-trail log. |
| `catalog_table` | `archive_catalog` | Table name for the restore catalog (batch IDs, file paths, checksums). |
| `compression_logs_table` | `compression_logs` | Table name for per-batch compression stats. |

### 8.3 Excluding specific tables

To permanently keep specific tables out of archiving regardless of what the
analyzer decides:

```json
"excluded_tables": "tblAlarmConfiguration, tblDeviceConfigVariableLog"
```

or as a JSON array: `"excluded_tables": ["tblAlarmConfiguration", "dbo.tblOther"]`.

Matching is case-insensitive and works whether you write the bare table name
or the schema-qualified name. Excluded tables show up in Option 3's report as
`skipped -> n/a | Excluded from archival by configuration (excluded_tables).`

### 8.4 A note on `server_disk_*` figures (Option 1)

These reflect the disk of the machine **running this Python app**, not
necessarily the database server's disk — if your app and your database run
on different machines, this figure won't match a `df -h` you run directly on
the database server. Every other storage figure (`storage_*`, `data_file_*`,
`log_file_*`) comes directly from the database engine itself and is always
accurate regardless of where the app runs.

---

## 9. Safety notes

- **Every table-level operation is transactional** — if an export or delete
  fails partway through, that table's changes are rolled back; nothing is
  left half-done.
- **One table's failure never stops the run** — Option 4 logs the error,
  marks that table `Failed` in the summary, and moves on to the next table.
- **Checksums are verified automatically before any restore** — a corrupted
  archive file is refused, not silently loaded.
- **Nothing is ever force-deleted while still referenced elsewhere** — rows
  still pointed at by another table's foreign key are excluded from deletion
  automatically, every run, without needing you to figure out table order by
  hand.
