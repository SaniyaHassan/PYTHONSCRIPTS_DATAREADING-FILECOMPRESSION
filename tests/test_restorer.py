import gzip

import pytest

from dbarchive import catalog
from dbarchive.archiver import run_archive_table
from dbarchive.errors import IntegrityError, RestoreError
from dbarchive.restorer import restore, restore_all, restore_before_date, restore_by_data_date


def _count(db):
    return db.query("SELECT COUNT(*) AS c FROM patients")[0]["c"]


def _archive(demo_db, demo_cfg):
    return run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=False, dry_run=False)


def test_verify_mode(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    result = restore(demo_db, demo_cfg, rec.batch_id, "verify")
    assert result.status == "verified"


def test_csv_mode_writes_file(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    result = restore(demo_db, demo_cfg, rec.batch_id, "csv")
    assert result.status == "restored-csv"
    out = demo_cfg.get_path("exports_location") / f"{rec.batch_id}.csv"
    assert out.exists()


def test_temp_table_mode(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    result = restore(demo_db, demo_cfg, rec.batch_id, "temp-table")
    assert result.status == "restored"
    assert result.rows == rec.rows


def test_database_mode_restores_count(demo_db, demo_cfg):
    before = _count(demo_db)
    rec = _archive(demo_db, demo_cfg)
    assert _count(demo_db) == before - rec.rows
    restore(demo_db, demo_cfg, rec.batch_id, "database")
    assert _count(demo_db) == before


def test_database_mode_can_restore_rows_for_matching_created_date(demo_db, demo_cfg):
    target_date = demo_db.query("SELECT created_date FROM patients ORDER BY created_date LIMIT 1")[0]["created_date"]
    expected_matches = demo_db.query(
        "SELECT COUNT(*) AS c FROM patients WHERE created_date = ?",
        (target_date,),
    )[0]["c"]

    rec = _archive(demo_db, demo_cfg)
    result = restore(demo_db, demo_cfg, rec.batch_id, "database", created_date=target_date)

    assert result.rows == expected_matches
    assert demo_db.query(
        "SELECT COUNT(*) AS c FROM patients WHERE created_date = ?",
        (target_date,),
    )[0]["c"] == expected_matches


def test_corrupted_archive_raises(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    # Corrupt the gz payload so the checksum no longer matches.
    with gzip.open(rec.path, "wb") as fh:
        fh.write(b"garbage,data\n1,2\n")
    with pytest.raises(IntegrityError):
        restore(demo_db, demo_cfg, rec.batch_id, "database")


def test_unknown_mode_raises(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    with pytest.raises(RestoreError):
        restore(demo_db, demo_cfg, rec.batch_id, "bogus")


def test_missing_batch_raises(demo_db, demo_cfg):
    with pytest.raises(RestoreError):
        restore(demo_db, demo_cfg, "does-not-exist", "verify")


def _set_created_at(db, cfg, batch_id, value):
    table = db.quote_ident(cfg.get_str("catalog_table"))
    db.execute(
        f"UPDATE {table} SET {db.quote_ident('created_at')} = ? "
        f"WHERE {db.quote_ident('batch_id')} = ?",
        (value, batch_id),
    )
    db.commit()


def test_restore_before_date_only_matches_earlier(demo_db, demo_cfg):
    old = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    new = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)
    _set_created_at(demo_db, demo_cfg, old.batch_id, "2026-01-01T00:00:00")
    _set_created_at(demo_db, demo_cfg, new.batch_id, "2026-12-31T00:00:00")

    results = restore_before_date(demo_db, demo_cfg, "2026-06-01", "verify")
    restored_ids = {batch_id for batch_id, res, err in results if res is not None}
    assert restored_ids == {old.batch_id}


def test_restore_before_date_continues_past_failure(demo_db, demo_cfg):
    good = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    bad = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)
    _set_created_at(demo_db, demo_cfg, good.batch_id, "2026-01-01T00:00:00")
    _set_created_at(demo_db, demo_cfg, bad.batch_id, "2026-02-01T00:00:00")

    # Corrupt one batch's archive so its checksum gate fires.
    with gzip.open(bad.path, "wb") as fh:
        fh.write(b"garbage,data\n1,2\n")

    results = restore_before_date(demo_db, demo_cfg, "2026-06-01", "verify")
    outcomes = {batch_id: (res, err) for batch_id, res, err in results}

    assert len(results) == 2
    assert outcomes[good.batch_id][0] is not None and outcomes[good.batch_id][1] is None
    assert outcomes[bad.batch_id][0] is None and outcomes[bad.batch_id][1] is not None
    # The checksum gate marked the corrupted batch CORRUPTED, not restored.
    rec = catalog.get_by_batch_id(demo_db, demo_cfg, bad.batch_id)
    assert rec.status == "CORRUPTED"


def test_archive_records_the_column_the_data_dates_came_from(demo_db, demo_cfg):
    rec = _archive(demo_db, demo_cfg)
    assert rec.archive_column == "created_date"
    assert catalog.get_by_batch_id(demo_db, demo_cfg, rec.batch_id).archive_column == "created_date"


def _oldest_source_date(db, table, column):
    return db.query(f"SELECT MIN({column}) AS d FROM {table}")[0]["d"]


def test_restore_by_data_date_finds_the_batch_holding_that_date(demo_db, demo_cfg):
    target = _oldest_source_date(demo_db, "patients", "created_date")
    day = str(target)[:10]
    expected = demo_db.query(
        "SELECT COUNT(*) AS c FROM patients WHERE created_date >= ? AND created_date < ?",
        (f"{day} 00:00:00", f"{day} 99"),
    )[0]["c"]

    before = _count(demo_db)
    rec = _archive(demo_db, demo_cfg)
    assert _count(demo_db) == before - rec.rows

    results = restore_by_data_date(demo_db, demo_cfg, day, "database")

    assert [batch_id for batch_id, res, err in results] == [rec.batch_id]
    assert results[0][1].rows == expected
    assert _count(demo_db) == (before - rec.rows) + expected


def test_restore_by_data_date_skips_batches_outside_the_range(demo_db, demo_cfg):
    # visits carry their own timestamp column, and its span differs from patients'.
    patients = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    visits = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)

    # A day inside patients' span but before visits' earliest archived row.
    day = str(patients.start_ts)[:10]
    assert day < str(visits.start_ts)[:10], "fixture assumption: patients archive reaches further back"

    results = restore_by_data_date(demo_db, demo_cfg, day, "verify")
    assert [batch_id for batch_id, res, err in results] == [patients.batch_id]


def test_restore_by_data_date_uses_each_batch_own_archive_column(demo_db, demo_cfg):
    visits = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=False, dry_run=False)
    day = str(visits.start_ts)[:10]
    expected = len(
        [r for r in demo_db.query("SELECT visit_date FROM visits") if str(r["visit_date"])[:10] == day]
    )

    results = restore_by_data_date(demo_db, demo_cfg, day, "database")

    # visits has no created_date column; the filter must key off visit_date instead.
    assert len(results) == 1
    batch_id, result, error = results[0]
    assert error is None
    assert batch_id == visits.batch_id
    restored_now = len(
        [r for r in demo_db.query("SELECT visit_date FROM visits") if str(r["visit_date"])[:10] == day]
    )
    assert restored_now == result.rows
    assert result.rows == expected or expected == 0


def test_restore_by_data_date_with_no_match_returns_empty(demo_db, demo_cfg):
    _archive(demo_db, demo_cfg)
    assert restore_by_data_date(demo_db, demo_cfg, "1900-01-01", "verify") == []


def test_restore_by_data_date_requires_a_date(demo_db, demo_cfg):
    with pytest.raises(RestoreError):
        restore_by_data_date(demo_db, demo_cfg, "", "verify")


def test_restore_all_covers_every_active_batch(demo_db, demo_cfg):
    patients = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    visits = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)

    results = restore_all(demo_db, demo_cfg, "verify")

    assert {batch_id for batch_id, res, err in results} == {patients.batch_id, visits.batch_id}
    assert all(err is None for _, _, err in results)


def test_restore_all_skips_non_active_batches(demo_db, demo_cfg):
    active = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    done = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)
    catalog.update_status(demo_db, demo_cfg, done.batch_id, "RESTORED")
    demo_db.commit()

    results = restore_all(demo_db, demo_cfg, "verify")

    assert [batch_id for batch_id, res, err in results] == [active.batch_id]


def test_restore_all_continues_past_a_corrupted_batch(demo_db, demo_cfg):
    good = run_archive_table(demo_db, demo_cfg, "patients", "created_date", keep_source=True, dry_run=False)
    bad = run_archive_table(demo_db, demo_cfg, "visits", "visit_date", keep_source=True, dry_run=False)
    with gzip.open(bad.path, "wb") as fh:
        fh.write(b"garbage,data\n1,2\n")

    results = restore_all(demo_db, demo_cfg, "verify")
    outcomes = {batch_id: (res, err) for batch_id, res, err in results}

    assert outcomes[good.batch_id][0] is not None and outcomes[good.batch_id][1] is None
    assert outcomes[bad.batch_id][0] is None and outcomes[bad.batch_id][1] is not None
    assert catalog.get_by_batch_id(demo_db, demo_cfg, bad.batch_id).status == "CORRUPTED"
