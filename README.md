# Database Archival & Compression CLI + Web GUI

An interactive application for database archival, export, compression, cataloging, and restore — usable either as a **CLI menu** (`app.py`) or a **browser-based GUI** (`webapp.py`). Both are two faces of the same `dbarchive` library, so they support the same four real database backends — **Microsoft SQL Server, PostgreSQL, MySQL, and SQLite** — plus a seeded SQLite **demo** backend (a small hospital-style `patients`/`visits` schema, auto-created on first run) for evaluation and tests. Point either one at whichever engine your server runs; behavior above the connection layer is identical for all of them.

The application is fully automatic: it discovers every archivable table and its best timestamp column itself. There is no "source table" to configure — you point it at a database and it figures out what to archive.

---

## Quick Start — run the whole system in under a minute (no database needed)

This is the fastest way to see every part of the system working end to end: the CLI, the web GUI, archiving, and restoring — all against a self-contained, seeded `demo` SQLite database (a small hospital-style schema with `patients` and `visits` tables). No SQL Server/PostgreSQL/MySQL install, no credentials, nothing to configure.

```bash
# 1. From the project root, create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Install dependencies (Flask + pytest; no DB drivers needed for the demo)
pip install -r requirements.txt

# 3. Run the automated test suite — confirms the library itself is healthy
python -m pytest tests -q
# Expect: "102 passed" and no failures/errors.
```

**Try the CLI menu:**

```bash
python app.py --backend demo --config sample_config.json
```

Walk the menu in order to see the whole pipeline work:

1. `1` — View Database Summary Report (shows `patients` and `visits` with row counts)
2. `3` — Analyze Database for Archival (both tables come back `eligible`)
3. `4` — Export and Archive Database (accept the default threshold; answer `n` to "Delete source rows?" the first time, so you keep the data to explore restore)
4. `5` — View Archive History (copy a Batch ID from the output)
5. `6` — Restore Archived Data → restore that batch in `verify` mode (checksum-only, always safe to try)
6. `7` — Configuration (inspect the active config, password masked)
7. `9` — Exit (`8` is Help, printed inline)

**Try the web GUI** (same backend, same data, browser instead of terminal):

```bash
python webapp.py --backend demo --config sample_config.json --port 5000
```

Then open **http://127.0.0.1:5000/** in a browser and click through, in this order: **Summary → Detailed → Analyze → Archive → History → Restore**. Every page should load without error; the Archive and Restore pages are forms — submit them to see the result page. See [Web GUI](#web-gui) below for a page-by-page description of what each one does.

Stop either one with `Ctrl+C`. Because the demo database is a real SQLite file (`demo.sqlite`, created next to `app.py`/`webapp.py` on first run — see [Notes](#notes)), state persists between the CLI and GUI runs and across restarts: archive it with the CLI, then open the GUI and its History page will show the same batch. Delete `demo.sqlite` (or just re-run — a missing `patients` table is auto-reseeded) any time you want a clean slate.

Once this works, move on to **Step 1** below to point the app at a real database instead of the demo.

## Project structure

- `app.py` – interactive CLI entry point
- `webapp.py` – browser-based GUI entry point (same backend, served over HTTP with Flask)
- `dbarchive/` – library package with config, database backends, inspection, analysis, archiving, cataloging, and restore logic
- `dbarchive/web.py` – the Flask app powering `webapp.py`; `dbarchive/templates/` and `dbarchive/static/` hold its pages and stylesheet
- `sample_config.json` – starter configuration for the demo (SQLite) backend
- `sqlserver_config.json` – starter configuration for the SQL Server backend (e.g. the `ArchiveTest` database)
- `postgres_config.json` / `mysql_config.json` / `sqlite_config.json` – written on demand when you save answers from the interactive connection wizard
- `tests/` – pytest regression tests

---

## Step 1: Transfer the project to your server

Copy the project directory from your local machine to the remote server:

```bash
scp -r /path/to/project username@server_ip:~
```

Copy to a specific directory on the server instead:

```bash
scp -r /path/to/project username@server_ip:/path/to/destination
```

Connect to the server:

```bash
ssh username@server_ip
```

## Step 2: Install requirements

Create and activate a virtual environment, then install dependencies:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Step 3: Set up the configuration file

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
  "dry_run": false,
  "excluded_tables": []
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
- `excluded_tables`: additional tables to force-skip during archival, regardless of eligibility (see below)

### 3a. Finding SQL Server connection details (if you don't already have them)

**Check installed ODBC drivers:**

```bash
odbcinst -q -d
```

View details for a specific driver:

```bash
odbcinst -q -d -n "ODBC Driver 18 for SQL Server"
```

**Find the SQL Server host and port:**

```bash
hostname
```

Check whether SQL Server is listening on the default port (1433):

```bash
ss -tlnp | grep 1433
```

or

```bash
sudo netstat -tlnp | grep 1433
```

**List available databases:**

Connect to SQL Server:

```bash
sqlcmd -S <server_name_or_ip> -U <username>
```

Then run:

```sql
SELECT name FROM sys.databases;
GO
```

Or execute the query directly:

```bash
sqlcmd -S <server_name_or_ip> -U <username> -P '<password>' -Q "SELECT name FROM sys.databases"
```

**List SQL Server logins:**

```sql
SELECT name
FROM sys.sql_logins;
GO
```

or

```sql
SELECT name
FROM sys.server_principals
WHERE type_desc = 'SQL_LOGIN';
GO
```

**Locate existing SQL Server connection configuration:**

Search for configuration files:

```bash
find ~ -type f \( -name "*.json" -o -name "*.env" -o -name "*.yaml" -o -name "*.yml" -o -name "*.ini" -o -name "*.conf" \)
```

Search configuration files for connection settings:

```bash
grep -R "server\|database\|user\|password\|driver" ~
```

or

```bash
grep -R "ODBC Driver" ~
```

**Verify the configured ODBC driver matches an installed one:**

```bash
odbcinst -q -d
```

For example, the `driver` field should read exactly:

```
ODBC Driver 18 for SQL Server
```

or

```
ODBC Driver 17 for SQL Server
```

### 3b. Excluding specific tables from archival

Beyond the app's own audit tables (always excluded automatically), you can exclude any other table by name using the `excluded_tables` setting. Matching is case-insensitive and accepts a bare name or a schema-qualified name.

As a JSON array:

```json
"excluded_tables": ["Categories", "dbo.SystemSettings"]
```

Or as a comma-separated string:

```json
"excluded_tables": "Categories, dbo.SystemSettings"
```

Any table listed here is always forced to `skipped` by both the analyze (option `3`) and export/archive (option `4`) workflows, the same as the app's own audit tables.

## Step 4: Install the driver for your chosen database

Drivers are optional and per-engine, imported lazily. SQLite needs nothing beyond the standard library, so the demo backend and the full test suite run with zero drivers installed. Install only the driver for the engine you actually use:

| Backend      | `backend` value | Install command                                             |
|--------------|-----------------|-------------------------------------------------------------|
| SQL Server   | `sqlserver`     | `pip install pyodbc` (plus OS-level ODBC Driver 18)         |
| PostgreSQL   | `postgresql`    | `pip install psycopg2-binary`                               |
| MySQL        | `mysql`         | `pip install pymysql`                                       |
| SQLite       | `sqlite`        | nothing extra needed                                        |
| Demo (SQLite)| `demo`          | nothing extra needed                                        |

If you pick an engine whose driver isn't installed, the CLI prints the exact `pip install` command and exits cleanly — never a stack trace.

## Step 5: Run the app

Run the interactive CLI menu:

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

## Step 6: Menu options explained

```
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

**1) View Database Summary Report** – high-level summary: table count, row counts, sizes.

**2) View Detailed Database Report** – full schema-level detail per table (columns, types, keys).

**3) Analyze Database for Archival** – scans every table in the connected database and, for each one:

- inspects its columns and picks the best timestamp/date column using a scoring model (lifecycle columns like `CreatedDate` beat modification columns like `UpdatedDate`, which beat generic date columns, which beat pure business dates like `DueDate` or `ExpiryDate`)
- skips tables with no usable timestamp column
- skips empty tables
- skips the application's own audit tables (`archive_history_table`, `catalog_table`, `compression_logs_table` from config), plus anything listed in `excluded_tables`

**4) Export and Archive Database** – reuses the same analysis as option `3`, then loops over every eligible table it finds. Asks:

- `Enter archive threshold in days:` (applied to every table in this run)
- `Delete source rows after archive? [Y/n]:` (applied to every table in this run)

Prints a summary:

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

If a table fails partway through (e.g. a locked table, a transient connection error), that failure is recorded and the run continues with the remaining tables — one bad table never stops the whole archive run. Each table's archive operation is transactional: a failure on one table rolls back only that table's changes and never affects any other table in the run. The archive table name recorded per batch is `<table>_archive`, created by mirroring the source table's columns. Export files are written atomically using a temporary file + rename pattern.

**5) View Archive History** – renders each archive as a labeled block, with the **Batch ID on its own clearly labeled line** so you can read and copy it before typing one in:

```
Batch ID : 20260420150312_ab12cd34ef56gh78
  Table    : Customers
  Rows     : 812
  Size     : 45.2 KB
  Status   : ACTIVE
  Created  : 2026-04-20T03:00:00
```

(the Batch ID itself is `<archived-at timestamp>_<16-hex-char random suffix>`, with no table name or dashes in it — copy it exactly as printed)

**6) Restore Archived Data** – opens a small submenu:

```
6. Restore Archived Data
   1) Restore one batch by Batch ID
   2) Restore the data that was in the database on a given date
   3) Restore all batches archived before a date
   4) Restore all archived files
```

Every restore mode — `verify` (checksum only, no writes), `csv` (decompress to `exports_location`), `temp-table` (load into a fresh `<table>_restore_<batch>` table), `database` (load back into the live source table) — is available from all four submenu options.

- **1) Restore one batch by Batch ID** lists the restorable (ACTIVE) batches first so you can copy a Batch ID, then asks for the batch id, a restore mode, and an optional created-date filter.
- **2) Restore by data date** restores whatever was in the source database on a given day — it reads the data's own clock (`start_ts`/`end_ts` recorded at archive time), finds every batch spanning that day, and replays only that day's rows.
- **3) Restore all before a date** is keyed off when the archive was *written* (`created_at`), not the data's own date — every ACTIVE batch archived before the cutoff, restored whole.
- **4) Restore all archived files** restores every ACTIVE batch there is, whole, no date filter at all.

Options 2–4 show the batches that will be affected, ask for confirmation, then restore each one. They keep going past any single batch's failure and print a per-batch result plus a final `X restored, Y failed (of N batches)` summary — one bad batch never aborts the rest of the run.

Every restore — single or bulk — goes through the same checksum gate: a batch whose archive file fails its checksum is marked `CORRUPTED` and never replayed into a live table. A `database`-mode restore that collides with rows already sitting in the source table (e.g. you archived without deleting the source, then tried to restore it back) is also caught cleanly — that batch is reported as `FAILED` with the underlying error, and the transaction is rolled back; it never leaves the table half-written or crashes the run.

**7) Configuration** – prints the currently loaded config (with the password masked).

**8) Help** – prints a one-line reminder of what the menu options do.

**9) Exit** – quits the CLI.

---

## Web GUI

`webapp.py` is a browser-based alternative to the CLI menu. It loads the config and connects to the database exactly the same way `app.py` does, then serves the same reports, analysis, archive, history, and restore workflows as web pages instead of a terminal menu — nothing about the underlying archival/compression/restore logic is different between the two.

Run it the same way you'd run the CLI, with the same flags:

```bash
python webapp.py --config sqlserver_config.json
python webapp.py --backend demo --config sample_config.json
```

With no `--backend`/`--config` flags it asks which engine you're connecting to in the terminal first (same wizard as `app.py`), then starts the web server once it has a connection.

By default the server only listens on `127.0.0.1` (this machine only). To reach it from your own laptop's browser after `ssh`-ing into the server, either bind it to all interfaces:

```bash
python webapp.py --config sqlserver_config.json --host 0.0.0.0 --port 5000
```

then open `http://<server_ip>:5000/` in a browser (make sure that port is allowed through any firewall/security group) — or, more securely, leave it on `127.0.0.1` and forward the port over SSH instead:

```bash
ssh -L 5000:localhost:5000 username@server_ip
```

then open `http://localhost:5000/` on your own machine. `--dry-run` and `--verbose` work the same as they do for `app.py`.

Reports are still written to `reports_location` and logs to `log_dir` just as they are from the CLI — every page write is the exact same library call the matching CLI menu option makes, just rendered as HTML instead of printed.

### Page-by-page walkthrough

| Page | URL | CLI equivalent | What it does |
|---|---|---|---|
| Home | `/` | — | Landing page with a link to every other page. |
| Summary | `/summary` | Menu `1` | High-level report: table count, row counts, sizes. |
| Detailed | `/detailed` | Menu `2` | Full schema per table — columns, types, nullability. |
| Analyze | `/analyze` | Menu `3` | Scans every table, shows `eligible` / `skipped` with the chosen timestamp column and reason. |
| Archive | `/archive` (GET shows the form, POST runs it) | Menu `4` | Enter a threshold in days and whether to delete source rows, then archives every eligible table and shows a processed/archived/skipped/failed summary. |
| History | `/history` | Menu `5` | Every archive batch ever recorded, with its Batch ID, table, rows, size, status, and created-at timestamp. |
| Configuration | `/configuration` | Menu `7` | The active config, password masked. |
| Restore menu | `/restore` | Menu `6` | Links to the four restore pages below. |
| Restore one batch | `/restore/single` | Restore submenu `1` | Lists restorable (ACTIVE) batches, then restores one by Batch ID in your chosen mode, with an optional created-date filter. |
| Restore by data date | `/restore/data-date` | Restore submenu `2` | Restores whatever was in the source database on a given day (matched on the data's own timestamp column), across every batch that spans that day. |
| Restore before a date | `/restore/before-date` | Restore submenu `3` | Restores every ACTIVE batch *archived* (written) before a cutoff date, whole. |
| Restore all | `/restore/all` | Restore submenu `4` | Restores every ACTIVE batch there is, whole. |

The four restore pages share the same **verify / csv / temp-table / database** mode choice as the CLI, and the same two-step flow for bulk restores: submitting the form first shows you exactly which batches match, and only submitting again with the confirmation checkbox ticked actually restores them. A checksum failure marks a batch `CORRUPTED` and refuses to restore it; a `database`-mode restore that collides with rows already in the source table is caught, rolled back, and reported per-batch as `FAILED` with the underlying error — it never crashes the page.

Any input error (bad batch id, missing date, a failed restore, etc.) is shown as a red flash banner at the top of the page you were on, not a raw error page.

Flask's built-in server prints a "development server" warning — that's expected for a small internal tool like this one; put a real WSGI server (gunicorn, waitress, etc.) in front of it if you ever need to expose it beyond trusted users on your own network.

## Testing

Run the test suite with:

```bash
python -m pytest tests -q
```

All 102 tests should pass with zero failures on a clean checkout with only `requirements.txt` installed (no database driver needed — the tests run entirely against the SQLite-backed demo database).

### Verifying the web GUI has no errors

With the server running (`python webapp.py --backend demo --config sample_config.json --port 5000`), every page should return `200 OK` and never a `500 Internal Server Error`. A quick way to sanity-check every GET page at once from another terminal:

```bash
for path in / /summary /detailed /analyze /archive /history /configuration \
            /restore /restore/single /restore/data-date /restore/before-date /restore/all; do
  code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:5000${path}")
  echo "$path -> $code"
done
```

Every line should read `200`. If a page ever does error, the terminal running `webapp.py` prints the full traceback (and it's also written to `log_dir`) — routine input mistakes (bad batch id, missing date, a restore that collides with existing rows) are caught and shown as a flash message instead, so a real traceback there means an actual bug worth reporting, not a user-error redirect.

## Notes

- Both `app.py` (CLI) and `webapp.py` (browser GUI, see [Web GUI](#web-gui)) are front ends over the same `dbarchive` library — pick whichever fits how you work; there's no functional difference between them.
- `sample_config.json` and `sqlserver_config.json` are starting points, not production configurations — replace the credentials before real use.
- Each non-SQLite backend requires its own driver (see Step 4); drivers are imported lazily, so a missing one only matters when that engine is selected.
- The `demo` backend writes its data to the SQLite file named in `sample_config.json`'s `database` field (`demo.sqlite` by default), created next to `app.py`/`webapp.py` on first run and reused on every run after — the `patients`/`visits` schema is (re)seeded automatically only when that file doesn't already have a `patients` table, so your demo archives and restores persist across restarts. Delete the file for a clean slate.
- Do not modify binaries, deployment files, or existing application logs.
- The service is intentionally isolated in this project folder and uses only the configured export/archive directories.