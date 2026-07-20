"""Interactive CLI menu and command helpers for the archival service."""

from __future__ import annotations

from pathlib import Path

from . import ArchiveError, catalog as catalog_mod
from .archive_analyzer import analyze_database
from .archiver import run_archive_all
from .config import Config
from .database import Database, make_database
from .inspector import inspect_database, inspect_database_details
from .logger import configure, get_logger
from .report_generator import ReportGenerator, render_batch_list
from .restorer import restore, restore_all, restore_before_date, restore_by_data_date, verify
from .utils import color_enabled, human_bytes

log = get_logger()


class CliApp:
    """Simple interactive CLI shell that exposes the main workflows."""

    def __init__(self, cfg: Config, db: Database) -> None:
        self.cfg = cfg
        self.db = db
        self.reporter = ReportGenerator(self.cfg.get_path("reports_location"))

    def run(self) -> int:
        while True:
            print("\n==================================================")
            print("DATABASE ARCHIVAL SERVICE")
            print("==================================================")
            print("1. Database Summary Report")
            print("2. Detailed Database Report")
            print("3. Analyze Database for Archival")
            print("4. Export and Archive Database")
            print("5. View Archive History")
            print("6. Restore Archived Data")
            print("7. Configuration")
            print("8. Help")
            print("9. Exit")
            try:
                choice = input("Select an option: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0

            if choice == "1":
                self.show_summary_report()
            elif choice == "2":
                self.show_detailed_report()
            elif choice == "3":
                self.analyze_archival_candidates()
            elif choice == "4":
                self.run_archive_workflow()
            elif choice == "5":
                self.show_history()
            elif choice == "6":
                self.restore_workflow()
            elif choice == "7":
                self.show_configuration()
            elif choice == "8":
                self.show_help()
            elif choice == "9":
                return 0
            else:
                print("Invalid choice.")

    def show_summary_report(self) -> None:
        summary = inspect_database(self.db)
        print("Database summary")
        print("=" * 24)
        for key, value in summary.items():
            if key.endswith("_bytes") and isinstance(value, (int, float)):
                print(f"{key}: {human_bytes(int(value))} ({int(value)} bytes)")
            else:
                print(f"{key}: {value}")
        self.reporter.write_json("database_summary", summary)

    def show_detailed_report(self) -> None:
        details = inspect_database_details(self.db)
        print("Detailed database report")
        print("=" * 24)
        for table in details:
            print(f"- {table['name']} ({table['row_count']} rows)")
            for column in table["columns"]:
                print(
                    f"  • {column['name']} [{column['data_type']}] "
                    f"nullable={column['nullable']} temporal={column['is_temporal']}"
                )
        self.reporter.write_json("database_details", details)

    def analyze_archival_candidates(self) -> None:
        report = analyze_database(self.db, self.cfg)
        for item in report:
            print(f"{item.name}: {item.status} -> {item.archive_column or 'n/a'} | {item.reason}")

    def run_archive_workflow(self) -> None:
        threshold = input("Enter archive threshold in days: ").strip() or str(self.cfg.get_int("default_threshold_days"))
        self.cfg._values["archive_age_days"] = int(threshold)
        delete_original = input("Delete source rows after archive? [Y/n]: ").strip().lower()
        keep_source = delete_original in ("n", "no")

        summary = run_archive_all(self.db, self.cfg, keep_source=keep_source, dry_run=self.cfg.get_bool("dry_run"))
        report_text = self._render_run_summary(summary)
        print(report_text)
        self.reporter.write_text("archive_run_summary", report_text)

    @staticmethod
    def _render_run_summary(summary) -> str:
        lines = [f"Processed {summary.processed} tables", ""]

        lines.append("Archived:")
        if summary.archived:
            for rec in summary.archived:
                lines.append(rec.source_table)
        else:
            lines.append("none")
        lines.append("")

        lines.append("Skipped:")
        if summary.skipped:
            for name, reason in summary.skipped:
                lines.append(f"{name} ({reason})")
        else:
            lines.append("none")
        lines.append("")

        lines.append("Failed:")
        if summary.failed:
            for name, reason in summary.failed:
                lines.append(f"{name} ({reason})")
        else:
            lines.append("none")

        return "\n".join(lines)

    def show_history(self) -> None:
        records = catalog_mod.query_catalog(self.db, self.cfg, None)
        print(self.reporter.render_archive_history(records))
        self.reporter.write_text("archive_history", self.reporter.render_archive_history(records))

    def restore_workflow(self) -> None:
        print("\nRestore Archived Data")
        print("  1) Restore one batch by Batch ID")
        print("  2) Restore the data that was in the database on a given date")
        print("  3) Restore all batches archived before a date")
        print("  4) Restore all archived files")
        choice = input("Select an option: ").strip()
        if choice == "2":
            self.restore_by_data_date_workflow()
        elif choice == "3":
            self.restore_before_date_workflow()
        elif choice == "4":
            self.restore_all_workflow()
        else:
            self.restore_single_workflow()

    def _active_batches(self):
        return catalog_mod.query_catalog(self.db, self.cfg, {"status": "ACTIVE"})

    @staticmethod
    def _ask_mode() -> str:
        return input("Restore mode [verify/csv/temp-table/database]: ").strip() or "verify"

    @staticmethod
    def _confirm(count: int) -> bool:
        answer = input(f"\nProceed to restore {count} batch(es)? [y/N]: ").strip().lower()
        if answer in ("y", "yes"):
            return True
        print("Aborted.")
        return False

    @staticmethod
    def _print_bulk_results(results) -> None:
        restored = failed = 0
        print()
        for batch_id, result, error in results:
            if error is not None:
                failed += 1
                print(f"[FAILED] {batch_id}: {error}")
            else:
                restored += 1
                print(f"[{result.status}] {batch_id}: {result.detail}")
        print(f"\nSummary: {restored} restored, {failed} failed (of {len(results)} batches).")

    def restore_single_workflow(self) -> None:
        print("\nRestorable batches:")
        print(render_batch_list(self._active_batches()))
        batch_id = input("\nEnter archive batch id: ").strip()
        mode = self._ask_mode()
        created_date = input("Enter created date to restore (leave blank for all rows): ").strip()
        result = restore(self.db, self.cfg, batch_id, mode, created_date=created_date or None)
        print(f"[{result.status}] {result.detail}")

    def restore_by_data_date_workflow(self) -> None:
        """Restore the rows that were created in the source database on one date.

        The date is matched against each archive's recorded source-data span, not
        against when the archive file was written.
        """
        data_date = input("Restore data created on (YYYY-MM-DD): ").strip()
        if not data_date:
            print("No date given; aborting.")
            return
        mode = self._ask_mode()

        affected = catalog_mod.find_by_data_date(self.db, self.cfg, data_date)
        print(f"\nArchives holding data from {data_date}:")
        print(render_batch_list(affected))
        if not affected:
            return
        if not self._confirm(len(affected)):
            return

        self._print_bulk_results(restore_by_data_date(self.db, self.cfg, data_date, mode))

    def restore_before_date_workflow(self) -> None:
        cutoff = input("Restore all batches archived before (YYYY-MM-DD): ").strip()
        if not cutoff:
            print("No cutoff date given; aborting.")
            return
        mode = self._ask_mode()

        affected = [
            rec for rec in self._active_batches() if str(rec.created_at) < cutoff
        ]
        print(f"\nBatches that will be restored (archived before {cutoff}):")
        print(render_batch_list(affected))
        if not affected:
            return
        if not self._confirm(len(affected)):
            return

        self._print_bulk_results(restore_before_date(self.db, self.cfg, cutoff, mode))

    def restore_all_workflow(self) -> None:
        mode = self._ask_mode()
        affected = self._active_batches()
        print("\nAll restorable archives:")
        print(render_batch_list(affected))
        if not affected:
            return
        if not self._confirm(len(affected)):
            return

        self._print_bulk_results(restore_all(self.db, self.cfg, mode))

    def show_configuration(self) -> None:
        print(self.cfg.mask())

    def show_help(self) -> None:
        print("Use the numbered menu to inspect the database, analyze archive candidates, run an archive, view history, or restore data.")


def build_cli_app(cfg: Config, db: Database) -> CliApp:
    return CliApp(cfg, db)


def run_cli(cfg: Config, db: Database) -> int:
    app = build_cli_app(cfg, db)
    return app.run()
