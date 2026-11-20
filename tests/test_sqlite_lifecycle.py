"""Behavior checks for SQLite artifacts using real databases and WAL files."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from api.lib import db, sqlite_lifecycle as lifecycle


#
# Verify snapshot consistency and replacement failures using real SQLite files.
#
class SQLiteLifecycleTests(unittest.TestCase):
    #
    # Create an isolated database fixture and register temporary-directory cleanup.
    #
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.live = self.root / "live.sqlite"
        db._initialize_database(self.live)
        self.archive = self.root / "backup.gz"

    #
    # Read archive payloads in insertion order for snapshot comparisons.
    #
    def rows(self, path):
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute("SELECT data FROM archive_records ORDER BY id").fetchall()

    #
    # Commit an archive payload to the selected fixture database.
    #
    def insert(self, path, value):
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                "INSERT INTO archive_records(timestamp, data) VALUES ('2026-11-29', ?)",
                (value,),
            )

    #
    # Verify snapshots include committed WAL data and exclude subsequent writes.
    #
    def test_backup_includes_committed_wal_while_writer_stays_open(self):
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute("INSERT INTO archive_records(timestamp, data) VALUES ('2026', 'wal')")
            writer.commit()
            self.assertTrue(Path(f"{self.live}-wal").exists())
            lifecycle.backup(self.live, self.archive)
            restored = self.root / "restored.sqlite"
            lifecycle.restore(self.archive, restored)
            self.assertEqual(self.rows(restored), [('wal',)])
            writer.execute("INSERT INTO archive_records(timestamp, data) VALUES ('2026', 'later')")
            writer.commit()
        self.assertEqual(self.rows(self.live), [('wal',), ('later',)])
        self.assertEqual(self.rows(restored), [('wal',)])

    #
    # Verify restoration discards changes made after the saved snapshot.
    #
    def test_restore_replaces_existing_database(self):
        self.insert(self.live, 'original')
        lifecycle.backup(self.live, self.archive)
        self.insert(self.live, 'later')
        lifecycle.restore(self.archive, self.live)
        self.assertEqual(self.rows(self.live), [('original',)])

    #
    # Verify rejected candidates preserve both the installed data and candidate files.
    #
    def test_corrupt_and_incompatible_candidates_preserve_destination(self):
        self.insert(self.live, 'preserved')
        corrupt = self.root / 'corrupt.sqlite'
        corrupt.write_bytes(b'not sqlite')
        incompatible = self.root / 'incompatible.sqlite'
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(incompatible)) as connection:
            connection.execute('CREATE TABLE unrelated(value)')
        #
        # Exercise each invalid candidate against the same preserved destination.
        #
        for candidate in (corrupt, incompatible):
            #
            # Identify the rejected candidate when reporting a preservation failure.
            #
            with self.subTest(candidate=candidate):
                #
                # Require the failure to propagate before checking preserved artifacts.
                #
                with self.assertRaises((sqlite3.DatabaseError, ValueError)):
                    lifecycle.replace_database(candidate, self.live)
                self.assertEqual(self.rows(self.live), [('preserved',)])
                self.assertTrue(candidate.exists())

    #
    # Verify decompression failure preserves live data and removes temporary staging.
    #
    def test_truncated_gzip_preserves_destination_and_cleans_staging(self):
        self.insert(self.live, 'preserved')
        lifecycle.backup(self.live, self.archive)
        self.archive.write_bytes(self.archive.read_bytes()[:20])
        #
        # Require the failure to propagate before checking preserved artifacts.
        #
        with self.assertRaises(EOFError):
            lifecycle.restore(self.archive, self.live)
        self.assertEqual(self.rows(self.live), [('preserved',)])
        self.assertFalse(any(path.is_dir() for path in self.root.iterdir()))

    #
    # Verify lock contention leaves the candidate and installed data available.
    #
    def test_busy_destination_preserves_both_databases(self):
        self.insert(self.live, 'original')
        candidate = self.root / 'candidate.sqlite'
        lifecycle.snapshot(self.live, candidate)
        #
        # Keep the fixture connection open for the database operation and close it afterward.
        #
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            #
            # Require the failure to propagate before checking preserved artifacts.
            #
            with self.assertRaises((sqlite3.OperationalError, RuntimeError)):
                lifecycle.replace_database(candidate, self.live)
            writer.rollback()
        self.assertEqual(self.rows(self.live), [('original',)])
        self.assertEqual(self.rows(candidate), [('original',)])

    #
    # Verify an atomic rename failure preserves both database files.
    #
    def test_failed_atomic_install_preserves_destination(self):
        self.insert(self.live, 'preserved')
        candidate = self.root / 'candidate.sqlite'
        lifecycle.snapshot(self.live, candidate)
        #
        # Simulate failure at installation after preparation has succeeded.
        #
        with patch.object(Path, 'replace', side_effect=OSError('install failed')):
            #
            # Require the failure to propagate before checking preserved artifacts.
            #
            with self.assertRaises(OSError):
                lifecycle.replace_database(candidate, self.live)
        self.assertEqual(self.rows(self.live), [('preserved',)])
        self.assertTrue(candidate.exists())

    #
    # Verify a missing backup source creates neither a database nor an archive.
    #
    def test_missing_source_does_not_create_database(self):
        missing = self.root / 'missing.sqlite'
        #
        # Require the failure to propagate before checking preserved artifacts.
        #
        with self.assertRaises(sqlite3.OperationalError):
            lifecycle.backup(missing, self.archive)
        self.assertFalse(missing.exists())
        self.assertFalse(self.archive.exists())
