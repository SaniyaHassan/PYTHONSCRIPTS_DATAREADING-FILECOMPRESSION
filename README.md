# Database Archival & Compression CLI + Web GUI

An interactive application for database archival, export, compression, cataloging, and restore — usable either as a **CLI menu** (`app.py`) or a **browser-based GUI** (`webapp.py`). Both are two faces of the same `dbarchive` library, so they support the same four real database backends — **Microsoft SQL Server, PostgreSQL, MySQL, and SQLite** — plus a seeded in-memory SQLite **demo** backend for evaluation and tests. Point either one at whichever engine your server runs; behavior above the connection layer is identical for all of them.

The application is fully automatic: it discovers every archivable table and its best timestamp column itself. There is no "source table" to configure — you point it at a database and it figures out what to archive.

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
1. View Database Summary Report
2. View Detailed Database Report
3. Analyze Database for Archival
4. Export and Archive Database
5. View Archive History
6. Restore Archived Data
7. Inspect Active Configuration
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
Batch ID : 20260420-Customers-ab12cd34
  Table    : Customers
  Rows     : 812
  Size     : 45.2 KB
  Status   : ACTIVE
  Created  : 2026-04-20T03:00:00
```

**6) Restore Archived Data** – opens a small submenu:

```
6. Restore Archived Data
   1) Restore one batch by Batch ID
   2) Restore all batches archived before a date
```

- **Restore one batch** lists the restorable (ACTIVE) batches first so you can copy a Batch ID, then asks for the batch id, a restore mode (`verify` / `csv` / `temp-table` / `database`), and an optional created-date filter.
- **Restore all before a date** asks for a cutoff date and a restore mode, shows the batches that will be affected, asks for confirmation, then restores each one. It keeps going past any single batch's failure and prints a per-batch result plus a final `X restored, Y failed, Z skipped` summary.

Every restore — single or bulk — goes through the same checksum gate: a batch whose archive file fails its checksum is marked `CORRUPTED` and never replayed into a live table.

**7) Inspect Active Configuration** – prints the currently loaded config (with the password masked).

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

The pages mirror the CLI menu options 1–7 (summary/detailed reports, analyze, export & archive, archive history, restore, configuration), including the same confirmation step before any bulk restore actually runs. Reports are still written to `reports_location` and logs to `log_dir` just as they are from the CLI.

Flask's built-in server prints a "development server" warning — that's expected for a small internal tool like this one; put a real WSGI server (gunicorn, waitress, etc.) in front of it if you ever need to expose it beyond trusted users on your own network.

## Testing

Run the test suite with:

```bash
python -m pytest tests -q
```

## Notes

- Both `app.py` (CLI) and `webapp.py` (browser GUI, see [Web GUI](#web-gui)) are front ends over the same `dbarchive` library — pick whichever fits how you work; there's no functional difference between them.
- `sample_config.json` and `sqlserver_config.json` are starting points, not production configurations — replace the credentials before real use.
- Each non-SQLite backend requires its own driver (see Step 4); drivers are imported lazily, so a missing one only matters when that engine is selected.
- Do not modify binaries, deployment files, or existing application logs.
- The service is intentionally isolated in this project folder and uses only the configured export/archive directories.