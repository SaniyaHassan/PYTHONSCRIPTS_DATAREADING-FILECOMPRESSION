"""Interactive first-run engine selection and connection wizard.

Keeps all the "ask the human which database they have and how to reach it"
logic out of ``app.py``. Everything here is pure input/output plus building a
``Config`` — no driver is imported and no connection is opened, so this module
stays importable with zero database drivers installed.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import DEFAULTS, Config

# backend name -> (menu label, default config filename, pip install hint)
ENGINES: dict[str, tuple[str, str, str]] = {
    "sqlserver": ("Microsoft SQL Server", "sqlserver_config.json", "pip install pyodbc"),
    "postgresql": ("PostgreSQL", "postgres_config.json", "pip install psycopg2-binary"),
    "mysql": ("MySQL", "mysql_config.json", "pip install pymysql"),
    "sqlite": ("SQLite", "sqlite_config.json", "(no extra driver needed)"),
}

_MENU_ORDER = ["sqlserver", "postgresql", "mysql", "sqlite"]

# The connection keys each engine actually uses, in save order. Everything else
# (paths, table names, thresholds) comes from DEFAULTS at load time.
_CONNECTION_KEYS: dict[str, list[str]] = {
    "sqlite": ["backend", "database"],
    "sqlserver": ["backend", "driver", "server", "database", "user", "password"],
    "postgresql": ["backend", "host", "port", "database", "user", "password"],
    "mysql": ["backend", "host", "port", "database", "user", "password"],
}

INSTALL_HINTS: dict[str, str] = {name: spec[2] for name, spec in ENGINES.items()}


def default_config_filename(backend: str) -> str:
    return ENGINES[backend][1] if backend in ENGINES else "config.json"


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        return default
    return answer or default


def select_engine() -> str:
    """Prompt for the database engine and return its backend name."""
    print("\nWhich database are you connecting to?")
    for index, name in enumerate(_MENU_ORDER, start=1):
        print(f"  {index}) {ENGINES[name][0]}")
    while True:
        choice = _ask("Select an option")
        if choice in {str(i) for i in range(1, len(_MENU_ORDER) + 1)}:
            return _MENU_ORDER[int(choice) - 1]
        print("Invalid choice. Enter a number from the list.")


def _collect_connection(backend: str) -> dict:
    """Ask for exactly the fields the chosen engine needs."""
    values = dict(DEFAULTS)
    values["backend"] = backend

    if backend == "sqlite":
        values["database"] = _ask("SQLite database file path", "data.sqlite")
        return values

    if backend == "sqlserver":
        values["driver"] = _ask("ODBC driver", "ODBC Driver 18 for SQL Server")
        values["server"] = _ask("Server (host,port)", "localhost,1433")
        values["database"] = _ask("Database name")
        values["user"] = _ask("User (blank for trusted connection)")
        if values["user"]:
            values["password"] = _ask("Password")
        return values

    # postgresql / mysql
    default_port = "5432" if backend == "postgresql" else "3306"
    values["host"] = _ask("Host", "localhost")
    values["port"] = _ask("Port", default_port)
    values["database"] = _ask("Database name")
    values["user"] = _ask("User")
    values["password"] = _ask("Password")
    return values


def _maybe_save(values: dict, backend: str) -> None:
    answer = _ask(
        f"Save these settings to {default_config_filename(backend)} for next time? [y/N]"
    ).lower()
    if answer not in ("y", "yes"):
        return
    keys = _CONNECTION_KEYS.get(backend, list(values))
    trimmed = {key: values[key] for key in keys if key in values}
    path = Path(default_config_filename(backend))
    path.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")
    print(f"Saved {path}.")


def build_config_interactively(backend: str) -> Config:
    """Load a matching config file if the user wants it, else collect + optionally save."""
    existing = Path(default_config_filename(backend))
    if existing.exists():
        answer = _ask(f"Found {existing}. Use it? [Y/n]").lower()
        if answer not in ("n", "no"):
            return Config.from_file(existing, {"backend": backend})

    values = _collect_connection(backend)
    _maybe_save(values, backend)
    return Config(values)
