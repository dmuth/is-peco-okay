import json
import os
from contextlib import closing
from datetime import datetime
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
        self.assertIn("2881 fake records", result.stdout)
        with closing(sqlite3.connect(self.database_path)) as connection:
            count, earliest, latest = connection.execute(
                """
                SELECT COUNT(*), MIN(timestamp), MAX(timestamp)
                FROM main_records
                """
            ).fetchone()
            self.assertEqual(count, 2881)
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
                25,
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
                13,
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
                self.assertEqual(count, hours * 12 + 1)
                self.assertEqual(
                    (datetime.fromisoformat(latest) - datetime.fromisoformat(earliest)).total_seconds(),
                    hours * 3600,
                )
                self.run_script("-r")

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
