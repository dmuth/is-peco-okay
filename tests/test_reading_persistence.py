"""Paired reading persistence through real SQLite transactions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from api import cron
from api.lib import db


#
# Exercise atomic paired writes and duplicate handling against isolated SQLite storage.
#
class ReadingPersistenceTests(unittest.TestCase):
    #
    # Create a temporary database and representative payloads; restore the environment
    # and remove storage through unittest cleanup callbacks.
    #
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "readings.sqlite"
        environment = patch.dict(os.environ, {"SQLITE_DATABASE_PATH": str(self.path)})
        environment.start()
        self.addCleanup(environment.stop)
        db.initialize_database()
        self.reading = {"PecoDateTime": "2026-11-04T12:00:00Z", "customers_outages": 2}
        self.archive = {"url": "https://example.test/data.json", "stats": {"value": 2}}
        self.timestamp = "2026-11-04 12:01:00"

    #
    # Return decoded status and archive rows in insertion order, closing the read connection.
    #
    def stored(self) -> tuple[list, list]:
        #
        # Read both tables through one connection without retaining a database handle.
        #
        with closing(sqlite3.connect(self.path)) as connection:
            return tuple(
                [
                    (timestamp, json.loads(payload))
                    for timestamp, payload in connection.execute(
                        f"SELECT timestamp, data FROM {table} ORDER BY id"
                    )
                ]
                for table in ("main_records", "archive_records")
            )

    #
    # Verify paired collection timestamps and that duplicate readings change neither table.
    #
    def test_pair_shares_collection_time_and_duplicate_writes_neither(self) -> None:
        #
        # Save the initial pair and capture its payloads before attempting a duplicate.
        #
        self.assertTrue(db.save_reading(self.reading, self.archive, self.timestamp))
        original = self.stored()
        self.assertEqual(original, (
            [(self.timestamp, self.reading)],
            [(self.timestamp, self.archive)],
        ))
        #
        # A later collection of the same reading must not replace either original payload.
        #
        self.assertFalse(db.save_reading(self.reading, {}, "2026-11-04 12:02:00"))
        self.assertEqual(self.stored(), original)

    #
    # Verify an archive failure rolls back status and a collector retry saves exactly one pair.
    #
    def test_archive_failure_rolls_back_and_collector_retry_saves_pair(self) -> None:
        #
        # Seed a committed pair so rollback can be checked against existing history.
        #
        db.save_reading(self.reading, self.archive, self.timestamp)
        original = self.stored()
        stats = {
            "date": "2026-11-04T12:10:00Z", "total_customers": 100,
            "total_customers_outage": 3, "total_outages": 1,
        }
        #
        # Install a trigger that rejects archive writes after the status insert has run.
        #
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("""
                CREATE TRIGGER reject_archive BEFORE INSERT ON archive_records
                BEGIN SELECT RAISE(ABORT, 'archive unavailable'); END
            """)
        #
        # Supply a fixed PECO response so failure and retries exercise the same reading.
        #
        with patch.object(cron.peco, "get_stats", return_value=(stats, self.archive["url"])):
            #
            # Require the database error to reach the collector without leaving a partial pair.
            #
            with self.assertRaisesRegex(sqlite3.IntegrityError, "archive unavailable"):
                cron.main()
            self.assertEqual(self.stored(), original)
            #
            # Remove the injected failure so the same reading can be retried successfully.
            #
            with closing(sqlite3.connect(self.path)) as connection, connection:
                connection.execute("DROP TRIGGER reject_archive")
            #
            # Retry and verify that status and raw response were both persisted.
            #
            cron.main()
            main, archive = self.stored()
            self.assertEqual((len(main), len(archive)), (2, 2))
            self.assertEqual(main[-1][1]["PecoDateTime"], stats["date"])
            self.assertEqual(archive[-1][1], {"url": self.archive["url"], "stats": stats})
            #
            # Repeat the successful collection to verify that its duplicate adds no rows.
            #
            saved = self.stored()
            cron.main()
            self.assertEqual(self.stored(), saved)

    #
    # Verify equivalent timestamp spellings remain distinct and only the latest status is checked.
    #
    def test_duplicate_policy_is_exact_and_checks_only_latest_status(self) -> None:
        #
        # Use different strings for the same instant to test exact-string duplicate semantics.
        #
        self.assertTrue(db.save_reading(self.reading, self.archive, self.timestamp))
        equivalent = {**self.reading, "PecoDateTime": "2026-11-04T12:00:00+00:00"}
        self.assertTrue(db.save_reading(equivalent, self.archive, self.timestamp))
        #
        # Equal collection times select the latest inserted status; an older reading
        # becomes eligible again once another timestamp string is latest.
        #
        self.assertFalse(db.save_reading(equivalent, self.archive, self.timestamp))
        self.assertTrue(db.save_reading(self.reading, self.archive, self.timestamp))
        self.assertEqual(tuple(map(len, self.stored())), (3, 3))

    #
    # Race two collectors for the same reading and require exactly one committed pair.
    #
    def test_concurrent_collectors_save_only_one_pair(self) -> None:
        #
        # Require both workers to arrive before either tries to persist the reading.
        #
        ready = Barrier(2)

        #
        # Synchronize competing workers before attempting the same paired write.
        #
        def collect() -> bool:
            ready.wait(timeout=10)
            return db.save_reading(self.reading, self.archive, self.timestamp)

        #
        # Use two workers to contend for the write transaction. Ten-second barrier and
        # fifteen-second result deadlines keep synchronization failures bounded.
        #
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(collect) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        #
        # Require one winner and one duplicate, with no partial or extra rows.
        #
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(tuple(map(len, self.stored())), (1, 1))
