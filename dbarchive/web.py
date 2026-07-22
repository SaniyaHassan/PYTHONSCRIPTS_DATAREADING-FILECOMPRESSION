"""Browser-based GUI for the archival service.

A thin Flask layer over the exact same functions the interactive CLI menu
(:mod:`dbarchive.cli`) calls — ``inspect_database``, ``analyze_database``,
``run_archive_all``, ``catalog.query_catalog``, ``restore*`` and friends. No
archival/compression/restore logic lives here; every route just collects a
form's input, calls the same library function the CLI would have called, and
renders the result as an HTML page instead of printing it.
"""

from __future__ import annotations

import os
import secrets

from flask import Flask, flash, redirect, render_template, request, url_for

from . import ArchiveError, catalog as catalog_mod
from .archive_analyzer import analyze_database
from .archiver import run_archive_all
from .cli import CliApp
from .config import Config
from .database import Database
from .inspector import inspect_database, inspect_database_details
from .logger import get_logger
from .report_generator import ReportGenerator
from .restorer import restore, restore_all, restore_before_date, restore_by_data_date
from .utils import human_bytes

log = get_logger()

_MODES = ("verify", "csv", "temp-table", "database")


def create_app(cfg: Config, db: Database) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("DBARCHIVE_SECRET_KEY") or secrets.token_hex(16)

    reporter = ReportGenerator(cfg.get_path("reports_location"))

    @app.context_processor
    def inject_globals():
        return {"backend": cfg.get_str("backend"), "database_name": cfg.get_str("database")}

    @app.errorhandler(ArchiveError)
    def handle_archive_error(exc: ArchiveError):
        flash(exc.message, "error")
        return redirect(request.referrer or url_for("index"))

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/summary")
    def summary():
        data = inspect_database(db)
        reporter.write_json("database_summary", data)
        return render_template("summary.html", summary=data, human_bytes=human_bytes)

    @app.route("/detailed")
    def detailed():
        tables = inspect_database_details(db)
        reporter.write_json("database_details", tables)
        return render_template("detailed.html", tables=tables)

    @app.route("/analyze")
    def analyze():
        report = analyze_database(db, cfg)
        return render_template("analyze.html", report=report)

    @app.route("/archive", methods=["GET", "POST"])
    def archive():
        if request.method == "POST":
            threshold = int(request.form.get("threshold_days") or cfg.get_int("default_threshold_days"))
            keep_source = request.form.get("delete_source") != "on"
            cfg._values["archive_age_days"] = threshold
            summary_result = run_archive_all(db, cfg, keep_source=keep_source, dry_run=cfg.get_bool("dry_run"))
            report_text = CliApp._render_run_summary(summary_result)
            reporter.write_text("archive_run_summary", report_text)
            return render_template("archive_result.html", summary=summary_result)
        return render_template("archive.html", default_threshold=cfg.get_int("default_threshold_days"))

    @app.route("/history")
    def history():
        records = catalog_mod.query_catalog(db, cfg, None)
        reporter.write_text("archive_history", reporter.render_archive_history(records))
        return render_template("history.html", records=records, human_bytes=human_bytes)

    @app.route("/configuration")
    def configuration():
        return render_template("configuration.html", config=cfg.mask())

    @app.route("/restore")
    def restore_menu():
        return render_template("restore.html")

    @app.route("/restore/single", methods=["GET", "POST"])
    def restore_single():
        active = catalog_mod.query_catalog(db, cfg, {"status": "ACTIVE"})
        result = None
        if request.method == "POST":
            batch_id = request.form.get("batch_id", "").strip()
            mode = request.form.get("mode", "verify")
            created_date = request.form.get("created_date", "").strip() or None
            if not batch_id:
                flash("A batch id is required.", "error")
            else:
                result = restore(db, cfg, batch_id, mode, created_date=created_date)
        return render_template(
            "restore_single.html", batches=active, modes=_MODES, result=result,
            human_bytes=human_bytes,
        )

    @app.route("/restore/data-date", methods=["GET", "POST"])
    def restore_data_date():
        matches = None
        data_date = request.form.get("data_date", "").strip()
        mode = request.form.get("mode", "verify")
        results = None
        if request.method == "POST":
            if not data_date:
                flash("A date is required.", "error")
            else:
                matches = catalog_mod.find_by_data_date(db, cfg, data_date)
                if request.form.get("confirm") == "1":
                    results = restore_by_data_date(db, cfg, data_date, mode)
        return render_template(
            "restore_bulk.html",
            title="Restore by data date",
            date_label="Restore data created on",
            action_url=url_for("restore_data_date"),
            date_value=data_date,
            mode=mode,
            modes=_MODES,
            matches=matches,
            results=results,
            human_bytes=human_bytes,
        )

    @app.route("/restore/before-date", methods=["GET", "POST"])
    def restore_before():
        matches = None
        cutoff = request.form.get("data_date", "").strip()
        mode = request.form.get("mode", "verify")
        results = None
        if request.method == "POST":
            if not cutoff:
                flash("A cutoff date is required.", "error")
            else:
                matches = [
                    rec for rec in catalog_mod.query_catalog(db, cfg, {"status": "ACTIVE"})
                    if str(rec.created_at) < cutoff
                ]
                if request.form.get("confirm") == "1":
                    results = restore_before_date(db, cfg, cutoff, mode)
        return render_template(
            "restore_bulk.html",
            title="Restore all batches archived before a date",
            date_label="Restore all batches archived before",
            action_url=url_for("restore_before"),
            date_value=cutoff,
            mode=mode,
            modes=_MODES,
            matches=matches,
            results=results,
            human_bytes=human_bytes,
        )

    @app.route("/restore/all", methods=["GET", "POST"])
    def restore_all_route():
        mode = request.form.get("mode", "verify")
        matches = catalog_mod.query_catalog(db, cfg, {"status": "ACTIVE"})
        results = None
        if request.method == "POST" and request.form.get("confirm") == "1":
            results = restore_all(db, cfg, mode)
        return render_template(
            "restore_all.html", matches=matches, mode=mode, modes=_MODES, results=results,
            human_bytes=human_bytes,
        )

    return app
