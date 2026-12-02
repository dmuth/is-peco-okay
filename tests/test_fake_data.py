import json
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from api.lib import db


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "fake-data.py"


class FakeDataScriptTests(unittest.TestCase):
    #
    # Create an isolated database fixture and register temporary-directory cleanup.
    #
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "db.sqlite"
        self.saved_path = Path(f"{self.database_path}-saved")
        db._initialize_database(self.database_path)
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("CREATE TABLE original (value TEXT)")
            connection.execute("INSERT INTO original VALUES ('preserved')")
        self.environment = os.environ.copy()
        self.environment["SQLITE_DATABASE_PATH"] = str(self.database_path)
        self.addCleanup(self.temp_dir.cleanup)

    def run_script(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *arguments],
            cwd=ROOT,
            env=self.environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_no_action_leaves_database_unchanged(self) -> None:
        result = self.run_script()

        self.assertIn("usage:", result.stdout)
        self.assertIn("-g, --generate", result.stdout)
        self.assertIn("-r, --restore", result.stdout)
        self.assertFalse(self.saved_path.exists())
        with closing(sqlite3.connect(self.database_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM original").fetchone()[0],
                "preserved",
            )

    #
    # Verify generation under a write lock preserves original data and removes the saved copy.
    #
    def test_busy_database_rejects_generation_without_losing_original(self) -> None:
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "-g"],
                cwd=ROOT, env=self.environment, capture_output=True, text=True,
                timeout=20,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(
                connection.execute("SELECT value FROM original").fetchone()[0],
                "preserved",
            )
            connection.rollback()
        self.assertFalse(self.saved_path.exists())

    #
    # Verify invalid saved data preserves both the live database and saved bytes.
    #
    def test_invalid_saved_database_preserves_current_and_saved_files(self) -> None:
        self.saved_path.write_bytes(b"invalid sqlite")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "-r"],
            cwd=ROOT, env=self.environment, capture_output=True, text=True,
            timeout=20,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.saved_path.read_bytes(), b"invalid sqlite")
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(self.database_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM original").fetchone()[0],
                "preserved",
            )

    def test_generate_and_restore(self) -> None:
        result = self.run_script("-g")

        self.assertTrue(self.saved_path.exists())
        self.assertIn("1441 fake records", result.stdout)
        with closing(sqlite3.connect(self.database_path)) as connection:
            count, earliest, latest = connection.execute(
                """
                SELECT COUNT(*), MIN(timestamp), MAX(timestamp)
                FROM main_records
                """
            ).fetchone()
            self.assertEqual(count, 1441)
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM archive_records"
                ).fetchone()[0],
                0,
            )
            samples = [
                json.loads(row[0])
                for row in connection.execute("SELECT data FROM main_records")
            ]
        self.assertEqual(
            (
                datetime.fromisoformat(latest) - datetime.fromisoformat(earliest)
            ).total_seconds(),
            10 * 24 * 60 * 60,
        )
        self.assertTrue(all(10 <= sample["outages"] <= 100 for sample in samples))
        self.assertTrue(
            all(100 <= sample["customers_outages"] <= 25_000 for sample in samples)
        )
        self.assertGreater(len({sample["outages"] for sample in samples}), 1)
        self.assertGreater(
            len({sample["customers_outages"] for sample in samples}),
            1,
        )
        self.assertTrue(
            all(
                abs(current["outages"] - previous["outages"]) <= 10
                for previous, current in zip(samples, samples[1:])
            )
        )
        self.assertTrue(
            all(
                abs(current["customers_outages"] - previous["customers_outages"])
                <= 100
                for previous, current in zip(samples, samples[1:])
            )
        )

        self.run_script("-r")

        self.assertFalse(self.saved_path.exists())
        with closing(sqlite3.connect(self.database_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM original").fetchone()[0],
                "preserved",
            )

    def test_repeated_generation_preserves_original(self) -> None:
        self.run_script("-g", "--hours", "1")
        saved_bytes = self.saved_path.read_bytes()
        result = self.run_script("-g", "--hours", "2")
        self.assertIn("Original database preserved", result.stdout)
        self.assertEqual(self.saved_path.read_bytes(), saved_bytes)
        with closing(sqlite3.connect(self.database_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM main_records").fetchone()[0],
                13,
            )
        self.run_script("-r")
        with closing(sqlite3.connect(self.database_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT value FROM original").fetchone()[0],
                "preserved",
            )

    def test_busy_database_rejects_regeneration_and_preserves_backup(self) -> None:
        self.run_script("-g", "--hours", "1")
        saved_bytes = self.saved_path.read_bytes()
        with closing(sqlite3.connect(self.database_path)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "-g", "--hours", "2"],
                cwd=ROOT, env=self.environment, capture_output=True, text=True,
                timeout=20,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM main_records").fetchone()[0],
                7,
            )
            connection.rollback()
        self.assertEqual(self.saved_path.read_bytes(), saved_bytes)

    def test_custom_durations(self) -> None:
        for option, value, hours in [("--hours", "6", 6), ("--days", "2", 48)]:
            with self.subTest(option=option):
                self.run_script("-g", option, value)
                with closing(sqlite3.connect(self.database_path)) as connection:
                    count, earliest, latest = connection.execute(
                        "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM main_records"
                    ).fetchone()
                self.assertEqual(count, hours * 6 + 1)
                self.assertEqual(
                    (datetime.fromisoformat(latest) - datetime.fromisoformat(earliest)).total_seconds(),
                    hours * 3600,
                )
                self.run_script("-r")

    def test_skipped_readings_repeat_backward_from_now(self) -> None:
        cases = (
            (0, 10, list(range(37))),
            (2, 2, [2, 3, 6, 7, 10, 11, 14, 15, 18, 19, 22, 23, 26, 27, 30, 31, 34, 35]),
            (19, 100, list(range(19, 37))),
            (36, 1, [36]),
        )
        for skipped, actual, retained_slots in cases:
            with self.subTest(skipped=skipped, actual=actual):
                before = datetime.now(timezone.utc).replace(second=0, microsecond=0)
                result = self.run_script(
                    "-g", "--hours", "6", "--skipped-readings", f"{skipped},{actual}",
                )
                after = datetime.now(timezone.utc).replace(second=0, microsecond=0)
                with closing(sqlite3.connect(self.database_path)) as connection:
                    rows = connection.execute(
                        "SELECT data FROM main_records ORDER BY reading_timestamp DESC"
                    ).fetchall()
                    self.assertEqual(connection.execute(
                        "SELECT COUNT(*) FROM archive_records"
                    ).fetchone()[0], 0)
                samples = [json.loads(row[0]) for row in rows]
                times = [datetime.fromisoformat(sample["PecoDateTime"].replace("Z", "+00:00"))
                         for sample in samples]
                # Recover the anchored endpoint from the first retained slot.
                end = times[0] + timedelta(minutes=10 * skipped)
                self.assertLessEqual(before, end)
                self.assertLessEqual(end, after)
                expected = [end - timedelta(minutes=10 * slot) for slot in retained_slots]
                self.assertEqual(times, expected)
                self.assertIn(f"{len(expected)} fake records", result.stdout)
                for previous, current in zip(samples, samples[1:]):
                    self.assertLessEqual(abs(current["outages"] - previous["outages"]), 10)
                    self.assertLessEqual(
                        abs(current["customers_outages"] - previous["customers_outages"]), 100,
                    )
                if skipped == 19:
                    self.assertTrue(all(time < end - timedelta(hours=3) for time in times))
                self.run_script("-r")

    def test_invalid_patterns_preserve_database_and_existing_backup(self) -> None:
        for saved in (False, True):
            if saved:
                self.run_script("-g", "--hours", "1")
            original = self.database_path.read_bytes()
            backup = self.saved_path.read_bytes() if saved else None
            for arguments in (
                ("-g", "--hours", "1", "--skipped-readings", "7,1"),
                ("-g", "--skipped-readings", "1"),
                ("-g", "--skipped-readings", "1,2,3"),
                ("-g", "--skipped-readings", "1.5,2"),
                ("-g", "--skipped-readings=-1,2"),
                ("-g", "--skipped-readings", "1,0"),
                ("-g", "--skipped-readings", "1,-2"),
                ("-g", "--skipped-readings", "x,y"),
                ("--skipped-readings", "0,1"),
                ("-r", "--skipped-readings", "0,1"),
            ):
                with self.subTest(saved=saved, arguments=arguments):
                    result = subprocess.run(
                        [sys.executable, str(SCRIPT), *arguments], cwd=ROOT,
                        env=self.environment, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(self.database_path.read_bytes(), original)
                    if saved:
                        self.assertEqual(self.saved_path.read_bytes(), backup)
                    else:
                        self.assertFalse(self.saved_path.exists())
                    if "7,1" in arguments:
                        self.assertIn("leaves no readings", result.stderr)

    def test_invalid_durations_leave_database_unchanged(self) -> None:
        cases = [
            ("-g", "--hours", "0"),
            ("-g", "--days", "-1"),
            ("-g", "--hours", "1.5"),
            ("-g", "--days", "invalid"),
            ("-g", "--hours", "1", "--days", "1"),
            ("--hours", "1"),
            ("-r", "--days", "1"),
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    [sys.executable, str(SCRIPT), *arguments],
                    cwd=ROOT, env=self.environment, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(self.saved_path.exists())
                with closing(sqlite3.connect(self.database_path)) as connection:
                    self.assertEqual(
                        connection.execute("SELECT value FROM original").fetchone()[0],
                        "preserved",
                    )


if __name__ == "__main__":
    unittest.main()
