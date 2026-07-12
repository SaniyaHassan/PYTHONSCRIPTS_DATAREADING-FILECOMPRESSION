import json

import app
from dbarchive.archiver import run_archive_table
from dbarchive.cli import CliApp
from dbarchive.config import Config
from dbarchive.database import make_database
from dbarchive.models import ArchiveRecord, ArchiveRunSummary
from dbarchive.report_generator import ReportGenerator, render_batch_list


def _sample_record(batch_id="20260420-Customers-ab12cd34"):
    return ArchiveRecord(
        batch_id=batch_id, source_table="Customers", archive_table="Customers_archive",
        filename="a.csv.gz", path="/tmp/a.csv.gz", start_ts="s", end_ts="e",
        rows=812, csv_bytes=100000, gz_bytes=46285, ratio=54.0, checksum="abc",
        created_at="2026-04-20T03:00:00", status="ACTIVE", notes=None,
    )


def test_history_shows_batch_id_as_labeled_field(tmp_path):
    reporter = ReportGenerator(str(tmp_path / "reports"))
    out = reporter.render_archive_history([_sample_record()])
    assert "Batch ID : 20260420-Customers-ab12cd34" in out
    assert "Table    : Customers" in out
    assert "Status   : ACTIVE" in out


def test_batch_list_shows_batch_id_field():
    out = render_batch_list([_sample_record("b-xyz")])
    assert "Batch ID : b-xyz" in out
    assert render_batch_list([]) == "(no restorable batches)"


def _cfg_file(tmp_path):
    cfg = {
        "backend": "demo",
        "database": str(tmp_path / "demo.sqlite"),
        "archive_age_days": 200,
        "archive_location": str(tmp_path / "archives"),
        "exports_location": str(tmp_path / "exports"),
        "reports_location": str(tmp_path / "reports"),
        "log_dir": str(tmp_path / "logs"),
    }
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return str(p)


def test_menu_launches_by_default(tmp_path, monkeypatch):
    cfg = _cfg_file(tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt="": "9")
    assert app.main(["--config", cfg]) == 0


def test_cli_helpers_work_for_demo_backend(tmp_path, capsys):
    cfg_path = _cfg_file(tmp_path)
    cfg = Config.from_file(cfg_path)
    db = make_database(cfg)
    try:
        db.seed_demo()  # type: ignore[attr-defined]
        cli = CliApp(cfg, db)
        cli.show_summary_report()
        cli.analyze_archival_candidates()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert "Database summary" in out
    assert "patients" in out or "created_date" in out


def test_archive_prompt_allows_keep_source(tmp_path, monkeypatch, capsys):
    cfg_path = _cfg_file(tmp_path)
    cfg = Config.from_file(cfg_path)
    db = make_database(cfg)
    try:
        db.seed_demo()  # type: ignore[attr-defined]
        cli = CliApp(cfg, db)
        inputs = iter(["30", "n"])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))

        called = {}

        def fake_run_archive_all(db_arg, cfg_arg, keep_source, dry_run):
            called["keep_source"] = keep_source
            rec = ArchiveRecord(
                batch_id="batch123", source_table="patients", archive_table="patients_archive",
                filename="a.csv.gz", path="/tmp/a.csv.gz", start_ts="s", end_ts="e",
                rows=5, csv_bytes=100, gz_bytes=30, ratio=70.0, checksum="abc",
                created_at="2026-07-08", status="ACTIVE", notes=None,
            )
            return ArchiveRunSummary(archived=[rec], skipped=[("visits", "no rows older than threshold")])

        monkeypatch.setattr("dbarchive.cli.run_archive_all", fake_run_archive_all)
        cli.run_archive_workflow()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert called["keep_source"] is True
    assert "Processed 2 tables" in out
    assert "Archived:" in out and "patients" in out
    assert "Skipped:" in out and "visits (no rows older than threshold)" in out
    assert "Failed:" in out and "none" in out


def _archived_cli(tmp_path):
    cfg = Config.from_file(_cfg_file(tmp_path))
    db = make_database(cfg)
    db.seed_demo()  # type: ignore[attr-defined]
    rec = run_archive_table(db, cfg, "patients", "created_date", keep_source=True, dry_run=False)
    return CliApp(cfg, db), db, rec


def test_restore_menu_offers_data_date_and_restore_all(tmp_path, monkeypatch, capsys):
    cli, db, _ = _archived_cli(tmp_path)
    try:
        monkeypatch.setattr("builtins.input", lambda prompt="": "")
        monkeypatch.setattr(CliApp, "restore_single_workflow", lambda self: None)
        cli.restore_workflow()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert "Restore the data that was in the database on a given date" in out
    assert "Restore all archived files" in out


def test_restore_by_data_date_workflow_restores_that_day(tmp_path, monkeypatch, capsys):
    cli, db, rec = _archived_cli(tmp_path)
    day = str(rec.start_ts)[:10]
    try:
        inputs = iter([day, "verify", "y"])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
        cli.restore_by_data_date_workflow()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert f"Archives holding data from {day}" in out
    assert rec.batch_id in out
    assert "1 restored, 0 failed" in out


def test_restore_by_data_date_workflow_reports_no_match(tmp_path, monkeypatch, capsys):
    cli, db, _ = _archived_cli(tmp_path)
    try:
        inputs = iter(["1900-01-01", "verify"])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
        cli.restore_by_data_date_workflow()
    finally:
        db.close()

    assert "(no restorable batches)" in capsys.readouterr().out


def test_restore_all_workflow_restores_every_active_batch(tmp_path, monkeypatch, capsys):
    cli, db, rec = _archived_cli(tmp_path)
    try:
        inputs = iter(["verify", "y"])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
        cli.restore_all_workflow()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert "All restorable archives:" in out
    assert rec.batch_id in out
    assert "1 restored, 0 failed" in out


def test_restore_all_workflow_aborts_without_confirmation(tmp_path, monkeypatch, capsys):
    cli, db, _ = _archived_cli(tmp_path)
    try:
        inputs = iter(["verify", "n"])
        monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
        cli.restore_all_workflow()
    finally:
        db.close()

    out = capsys.readouterr().out
    assert "Aborted." in out
    assert "restored, 0 failed" not in out
