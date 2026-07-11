# Database Archival & Compression CLI

A single interactive CLI menu application for database archival, export, compression, cataloging, and restore. It supports four real database backends — **Microsoft SQL Server, PostgreSQL, MySQL, and SQLite** — plus a seeded in-memory SQLite **demo** backend for evaluation and tests. Point it at whichever engine your server runs; behavior above the connection layer is identical for all of them.

The application is fully automatic: it discovers every archivable table and its best timestamp column itself. There is no "source table" to configure — you point it at a database and it figures out what to archive.

## What the program does

This CLI app provides:

- database summary and detailed schema reports
- automatic archival-candidate analysis across every table in the database, based on detected timestamp columns
- export of rows older than a threshold, for every eligible table in one run
- compression of exported data into `.gz` archive files
- recording archive history, archive catalog, and compression-log metadata
- optional deletion of source rows after archiving
- restoration of archived batches

## Project structure

- `app.py` – interactive CLI entry point
- `dbarchive/` – library package with config, database backends, inspection, analysis, archiving, cataloging, and restore logic
- `sample_config.json` – starter configuration for the demo (SQLite) backend
- `sqlserver_config.json` – starter configuration for the SQL Server backend (e.g. the `ArchiveTest` database)
- `postgres_config.json` / `mysql_config.json` / `sqlite_config.json` – written on demand when you save answers from the interactive connection wizard
- `tests/` – pytest regression tests

## Quick start

1. Create and activate a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Run the interactive CLI menu:

```bash
python app.py
```

With no `--backend`/`--config` flags, the app first asks which engine you're connecting to:

```
Which database are you connecting to?
  1) Microsoft SQL Server
  2) PostgreSQL
  3) MySQL
  4) SQLite
Select an option:
```

If a matching config file already exists (`sqlserver_config.json`, `postgres_config.json`, `mysql_config.json`, `sqlite_config.json`) it offers to use it; otherwise it collects the connection fields that engine needs and offers to save them for next time.

For scripted/automated runs, pass `--config` or `--backend` to skip the prompt entirely:

```bash
python app.py --config sqlserver_config.json
python app.py --backend demo --config sample_config.json
```

## Database backends and drivers

Drivers are optional and per-engine, imported lazily. SQLite needs nothing beyond the standard library, so the demo backend and the full test suite run with zero drivers installed. Install only the driver for the engine you actually use:

| Backend      | `backend` value | Install command                                             |
|--------------|-----------------|-------------------------------------------------------------|
| SQL Server   | `sqlserver`     | `pip install pyodbc` (plus OS-level ODBC Driver 18)         |
| PostgreSQL   | `postgresql`    | `pip install psycopg2-binary`                               |
| MySQL        | `mysql`         | `pip install pymysql`                                       |
| SQLite       | `sqlite`        | nothing extra needed                                        |
| Demo (SQLite)| `demo`          | nothing extra needed                                        |

If you pick an engine whose driver isn't installed, the CLI prints the exact `pip install` command and exits cleanly — never a stack trace.

From the menu you can:

- view a database summary report
- view a detailed database report
- analyze every table for archival suitability
- run an export/archive cycle across every eligible table
- review archive history
- restore archived data
- inspect the active configuration

## How table and column discovery works

Choosing menu option `3` ("Analyze Database for Archival") scans every table in the connected database and, for each one:

- inspects its columns and picks the best timestamp/date column using a scoring model (lifecycle columns like `CreatedDate` beat modification columns like `UpdatedDate`, which beat generic date columns, which beat pure business dates like `DueDate` or `ExpiryDate`)
- skips tables with no usable timestamp column
- skips empty tables
- skips the application's own audit tables (`archive_history_table`, `catalog_table`, `compression_logs_table` from config) so the app never tries to archive its own history

Choosing menu option `4` ("Export and Archive Database") reuses this exact same analysis, then loops over every eligible table it finds:

```
Processed 15 tables

Archived:
Customers
Orders
AuditLogs
Documents
SensorData

Skipped:
ArchiveHistory (empty)
SystemSettings (no timestamp)
Categories (no rows older than threshold)

Failed:
none
```

If a table fails partway through (e.g. a locked table, a transient connection error), that failure is recorded and the run continues with the remaining tables — one bad table never stops the whole archive run.

## Option 4 behavior

When you choose `4`, the CLI asks:

- `Enter archive threshold in days:` (applied to every table in this run)
- `Delete source rows after archive? [Y/n]:` (applied to every table in this run)

If you answer `n` or `no`, each table's archive keeps the original rows in that source table.

## Viewing archive history (Batch IDs)

"View Archive History" (menu option `5`) and the restore workflow render each archive as a labeled block, with the **Batch ID on its own clearly labeled line** so you can read and copy it before typing one in:

```
Batch ID : 20260420-Customers-ab12cd34
  Table    : Customers
  Rows     : 812
  Size     : 45.2 KB
  Status   : ACTIVE
  Created  : 2026-04-20T03:00:00
```

## Restoring data (menu option 6)

Option `6` opens a small submenu:

```
6. Restore Archived Data
   1) Restore one batch by Batch ID
   2) Restore all batches archived before a date
```

- **Restore one batch** lists the restorable (ACTIVE) batches first so you can copy a Batch ID, then asks for the batch id, a restore mode (`verify` / `csv` / `temp-table` / `database`), and an optional created-date filter.
- **Restore all before a date** asks for a cutoff date and a restore mode, shows the batches that will be affected, asks for confirmation, then restores each one. It keeps going past any single batch's failure and prints a per-batch result plus a final `X restored, Y failed, Z skipped` summary.

Every restore — single or bulk — goes through the same checksum gate: a batch whose archive file fails its checksum is marked `CORRUPTED` and never replayed into a live table.

## Configuration

The configuration file contains **only connection settings and global settings** — there is no table name or column name in it anywhere:

```json
{
  "backend": "sqlserver",
  "driver": "ODBC Driver 18 for SQL Server",
  "server": "localhost,1433",
  "database": "ArchiveTest",
  "user": "sa",
  "password": "Database123!",

  "archive_location": "archives",
  "exports_location": "exports",
  "reports_location": "reports",

  "archive_history_table": "ArchiveHistory",
  "catalog_table": "ArchiveCatalog",
  "compression_logs_table": "CompressionLogs",

  "compression_type": "gzip",
  "export_format": "csv",

  "default_threshold_days": 30,
  "log_dir": "logs",
  "dry_run": false
}
```

Key fields:

- `backend`: `demo`, `sqlite`, `sqlserver`, `postgresql`, or `mysql`
- `driver` / `server`: SQL Server connection details
- `host` / `port`: PostgreSQL and MySQL connection details (defaults: 5432 / 3306)
- `database` / `user` / `password`: connection details (for SQLite/`sqlite`, `database` is the file path; unused fields are ignored per backend)
- `archive_location` / `exports_location` / `reports_location` / `log_dir`: output directories
- `archive_history_table` / `catalog_table` / `compression_logs_table`: names of the three audit tables the app creates and writes to on the target database — also the tables the analyzer always excludes from archival
- `default_threshold_days`: the value pre-filled at the "Enter archive threshold in days" prompt
- `dry_run`: when true, the archive workflow reports what it would do without writing anything

This file is used with the SQL Server `ArchiveTest` database:

```bash
python app.py --config sqlserver_config.json
```

## Testing

Run the test suite with:

```bash
python -m pytest tests -q
```

## Notes

- This project is currently a CLI-only application; there is no web server component.
- `sample_config.json` and `sqlserver_config.json` are starting points, not production configurations — replace the credentials before real use.
- Each non-SQLite backend requires its own driver (see the backends/drivers table above); drivers are imported lazily, so a missing one only matters when that engine is selected.
- Each table's archive operation is transactional: if anything fails for that table, the rollback preserves that table's source data. A failure on one table does not affect any other table in the same run.
- The archive table name recorded per batch is `<table>_archive`, created by mirroring the source table's columns.
- Export files are written atomically using a temporary file + rename pattern.
- Do not modify binaries, deployment files, or existing application logs.
- The service is intentionally isolated in this project folder and uses only the configured export/archive directories.
