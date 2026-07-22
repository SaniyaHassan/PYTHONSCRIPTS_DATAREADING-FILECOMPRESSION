#!/usr/bin/env python3
"""Entry point for the browser-based GUI.

Same config/backend loading as ``app.py`` (see that file for the CLI menu
version); once a ``Database`` is connected, this hands off to the Flask app in
``dbarchive.web`` instead of the interactive terminal menu.
"""

from __future__ import annotations

import argparse
import sys

from dbarchive import ArchiveError, __version__
from dbarchive.config import Config
from dbarchive.database import make_database
from dbarchive.logger import configure, get_logger
from dbarchive.web import create_app
from dbarchive.wizard import (
    INSTALL_HINTS,
    build_config_interactively,
    select_engine,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="webapp.py",
        description="Start the browser-based archival GUI.",
    )
    parser.add_argument("--config", help="Path to JSON config (skips interactive engine selection)")
    parser.add_argument(
        "--backend",
        choices=["demo", "sqlite", "sqlserver", "postgresql", "mysql"],
        help="Override the backend (skips interactive engine selection)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing")
    parser.add_argument("--verbose", action="store_true", help="Debug-level logging")
    parser.add_argument("--host", default="127.0.0.1", help="Interface to bind (use 0.0.0.0 to allow other machines to connect)")
    parser.add_argument("--port", type=int, default=5000, help="Port to listen on")
    parser.add_argument("--version", action="version", version=f"dbarchive {__version__}")
    return parser


def _load(args: argparse.Namespace) -> Config:
    """Build the Config -- identical logic to app.py's ``_load``."""
    if args.config or args.backend:
        overrides = {}
        if args.backend:
            overrides["backend"] = args.backend
        cfg = Config.from_file(args.config or "sample_config.json", overrides)
    else:
        cfg = build_config_interactively(select_engine())

    if args.dry_run:
        cfg._values["dry_run"] = True
    return cfg


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = get_logger()
    try:
        cfg = _load(args)
    except ArchiveError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1

    configure(cfg.get_path("log_dir"), verbose=args.verbose)
    try:
        db = make_database(cfg)
    except ArchiveError as exc:
        backend = cfg.get_str("backend")
        hint = INSTALL_HINTS.get(backend)
        print(f"Error: {exc.message}", file=sys.stderr)
        if hint and "(no extra" not in hint:
            print(f"Install the {backend} driver with:  {hint}", file=sys.stderr)
        return 1

    app = create_app(cfg, db)
    print(f"\nDatabase Archival GUI running at http://{args.host}:{args.port}/  (Ctrl+C to stop)")
    try:
        app.run(host=args.host, port=args.port, threaded=False)
    except ArchiveError as exc:
        print(f"Error: {exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:  # unexpected: log the full trace, show a short line
        log.exception("Unexpected failure")
        print(f"Unexpected error: {exc} (see logs)", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
