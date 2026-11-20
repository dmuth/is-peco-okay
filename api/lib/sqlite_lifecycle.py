"""Consistent SQLite snapshots and offline, validated database replacement.

Replacement requires all database users to be stopped. Lock checks detect
contention, but cannot establish that every other process has closed its handle.
"""

import argparse
from contextlib import closing
import gzip
from pathlib import Path
import shutil
import sqlite3
import tempfile


#
# Require the columns used by the application while allowing additional schema fields.
#
_EXPECTED_COLUMNS = {
    "main_records": {"id", "timestamp", "data", "reading_timestamp"},
    "archive_records": {"id", "timestamp", "data"},
}


#
# Open an existing database without waiting for locks or creating a missing file.
#
def _connect(path: Path) -> sqlite3.Connection:
    #
    # Read/write URI mode rejects missing sources and candidates.
    #
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0)


#
# Reject corrupt databases and schemas missing the required outage columns.
#
def _validate(connection: sqlite3.Connection) -> None:
    #
    # Require SQLite to report a structurally healthy database.
    #
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    #
    # Check each required table against the minimum supported schema.
    #
    for table, expected in _EXPECTED_COLUMNS.items():
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        #
        # Require all columns consumed by the outage application.
        #
        if not expected <= columns:
            raise ValueError(f"Incompatible outage database: {table} columns")


#
# Checkpoint WAL and probe exclusive access before offline file replacement.
#
def _prepare_offline(path: Path) -> None:
    #
    # Let SQLite checkpoint and retire its own sidecars before replacement.
    #
    with closing(_connect(path)) as connection:
        result = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        #
        # Refuse replacement when the checkpoint reports contention.
        #
        if result[0] != 0:
            raise RuntimeError("Database is busy; stop application and collector first")
        #
        # Leaving WAL detects retained readers and lets SQLite retire sidecars.
        #
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("BEGIN EXCLUSIVE")
        connection.rollback()


def snapshot(source: Path, destination: Path) -> None:
    """Write a validated, standalone SQLite snapshot, including committed WAL."""
    source, destination = Path(source), Path(destination)
    #
    # Reject aliases of the same file before staging or replacement.
    #
    if source.resolve() == destination.resolve():
        raise ValueError("Snapshot destination must differ from source")
    #
    # Stage beside the destination so installation stays on the same filesystem.
    #
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "snapshot.sqlite"
        #
        # Use SQLite backup to include committed WAL data in a standalone snapshot.
        #
        with closing(_connect(source)) as reader, closing(sqlite3.connect(staged)) as writer:
            reader.backup(writer)
            _validate(writer)
            writer.execute("PRAGMA journal_mode=DELETE")
        staged.replace(destination)


def replace_database(candidate: Path, destination: Path) -> None:
    """Validate and atomically install a standalone candidate; users must stop.

    The candidate is consumed on success. On failure, destination data remains.
    Candidate and destination must reside on the same filesystem.
    """
    candidate, destination = Path(candidate), Path(destination)
    #
    # Reject aliases of the same file before staging or replacement.
    #
    if candidate.resolve() == destination.resolve():
        raise ValueError("Replacement candidate must differ from destination")
    #
    # Validate the candidate before touching the destination.
    #
    with closing(_connect(candidate)) as connection:
        _validate(connection)
    #
    # Require stopped database users; lock probes cannot prove every handle is closed.
    #
    _prepare_offline(candidate)
    #
    # Prepare an existing destination before replacing its inode.
    #
    if destination.exists():
        _prepare_offline(destination)
    #
    # Reject orphaned sidecars rather than discarding recovery data.
    #
    elif any(Path(f"{destination}{suffix}").exists() for suffix in ("-wal", "-shm")):
        raise RuntimeError("Destination has SQLite sidecars; recover it before replacement")
    #
    # Consume the candidate with an atomic rename on the same filesystem.
    #
    candidate.replace(destination)


def backup(source: Path, destination: Path) -> None:
    """Create a gzip-compressed SQLite snapshot without exposing partial output."""
    destination = Path(destination)
    #
    # Reject aliases of the same file before staging or replacement.
    #
    if Path(source).resolve() == destination.resolve():
        raise ValueError("Backup source and destination must differ")
    #
    # Stage beside the destination so installation stays on the same filesystem.
    #
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "snapshot.sqlite"
        snapshot(source, staged)
        compressed = Path(directory) / "snapshot.gz"
        #
        # Close both streams before installing or validating the staged output.
        #
        with staged.open("rb") as reader, gzip.open(compressed, "wb") as writer:
            shutil.copyfileobj(reader, writer)
        compressed.replace(destination)


def restore(source: Path, destination: Path) -> None:
    """Stage, validate, and install a compressed snapshot with users stopped."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    #
    # Stage beside the destination so installation stays on the same filesystem.
    #
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "restore.sqlite"
        #
        # Close both streams before installing or validating the staged output.
        #
        with gzip.open(source, "rb") as reader, staged.open("wb") as writer:
            shutil.copyfileobj(reader, writer)
        replace_database(staged, destination)


#
# Parse source and destination paths and dispatch the requested lifecycle operation.
#
def main() -> None:
    #
    # Keep module documentation as CLI help and dispatch only supported operations.
    #
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    {"backup": backup, "restore": restore}[args.operation](args.source, args.destination)


#
# Run the command only when invoked as a module or script.
#
if __name__ == "__main__":
    main()
