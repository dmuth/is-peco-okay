#!/usr/bin/env python3
"""Temporarily replace the outage database with generated sample data."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import sqlite3
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _database_paths() -> tuple[Path, Path]:
    configured_path = Path(os.environ.get("SQLITE_DATABASE_PATH", "db.sqlite")).expanduser()
    database_path = configured_path if configured_path.is_absolute() else ROOT / configured_path
    database_path = database_path.resolve()
    os.environ["SQLITE_DATABASE_PATH"] = str(database_path)
    return database_path, Path(f"{database_path}-saved")


def _create_fake_database(
    database_path: Path, hours: int, skipped_readings: tuple[int, int],
) -> int:
    from api.lib import db

    db.get_table("main")
    db.get_table("archive")

    sample_count = hours * 6 + 1
    skipped, actual = skipped_readings
    end_time = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    customers = 2_000_000
    outages = random.randint(10, 100)
    customers_outages = random.randint(100, 25_000)
    records = []
    for index in range(sample_count):
        # Anchor skip/keep cycles at the newest slot, while inserting oldest first.
        slots_back = sample_count - index - 1
        if slots_back % (skipped + actual) < skipped:
            continue
        reading_time = end_time - timedelta(minutes=10 * slots_back)
        if records:
            outages = min(100, max(10, outages + random.randint(-10, 10)))
            customers_outages = min(
                25_000,
                max(100, customers_outages + random.randint(-100, 100)),
            )
        data = {
            "PecoDateTime": reading_time.isoformat().replace("+00:00", "Z"),
            "customers": customers,
            "customers_outages": customers_outages,
            "outages": outages,
            "customers_active_percent": (
                f"{(100 - customers_outages / customers * 100):.3f}"
            ),
        }
        records.append(
            (
                reading_time.strftime("%Y-%m-%d %H:%M:%S"),
                json.dumps(data, separators=(",", ":")),
                db.parse_timestamp_microseconds(reading_time.isoformat()),
            )
        )

    with closing(sqlite3.connect(database_path, timeout=30)) as connection:
        with connection:
            connection.executemany(
                """
                INSERT INTO main_records (timestamp, data, reading_timestamp)
                VALUES (?, ?, ?)
                """,
                records,
            )
    return len(records)


#
# Stage sample data, save the original snapshot, and install the replacement offline.
#
def _generate(
    database_path: Path, saved_path: Path, hours: int, skipped_readings: tuple[int, int],
) -> None:
    #
    # Require the source database to exist before attempting replacement.
    #
    if not database_path.is_file():
        raise FileNotFoundError(f"Database does not exist: {database_path}")
    #
    # Reuse a previously saved original without overwriting it.
    #
    if saved_path.exists() and not saved_path.is_file():
        raise ValueError(f"Saved database is not a file: {saved_path}")
    save_original = not saved_path.exists()

    from api.lib import sqlite_lifecycle

    #
    # Stage beside the destination so installation stays on the same filesystem.
    #
    with tempfile.TemporaryDirectory(dir=database_path.parent) as directory:
        staged = Path(directory) / "fake.sqlite"
        os.environ["SQLITE_DATABASE_PATH"] = str(staged)
        #
        # Restore the configured live path even when sample generation fails.
        #
        try:
            count = _create_fake_database(staged, hours, skipped_readings)
        finally:
            #
            # Restore the live database setting before taking its snapshot.
            #
            os.environ["SQLITE_DATABASE_PATH"] = str(database_path)
        if save_original:
            sqlite_lifecycle.snapshot(database_path, saved_path)
        #
        # Remove only a newly created snapshot if installation fails.
        #
        try:
            sqlite_lifecycle.replace_database(staged, database_path)
        #
        # Preserve an original saved by an earlier run on installation failure.
        #
        except Exception:
            if save_original:
                saved_path.unlink()
            raise

    print(f"Generated {count} fake records in {database_path}.")
    if save_original:
        print(f"Original database saved as {saved_path}.")
    else:
        print(f"Original database preserved at {saved_path}.")


#
# Install the saved database after validating it and checking offline access.
#
def _restore(database_path: Path, saved_path: Path) -> None:
    #
    # Require the source database to exist before attempting replacement.
    #
    if not saved_path.is_file():
        raise FileNotFoundError(f"Saved database does not exist: {saved_path}")

    from api.lib import sqlite_lifecycle

    sqlite_lifecycle.replace_database(saved_path, database_path)
    print(f"Restored database from {saved_path}.")


def _positive_integer(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive whole number") from None
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive whole number")
    return number


def _skipped_readings(value: str) -> tuple[int, int]:
    try:
        skipped, actual = (int(part) for part in value.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(
            "must be X,Y with X >= 0 skipped readings and Y >= 1 actual readings"
        ) from None
    if skipped < 0 or actual < 1:
        raise argparse.ArgumentTypeError(
            "must be X,Y with X >= 0 skipped readings and Y >= 1 actual readings"
        )
    return skipped, actual


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "-g",
        "--generate",
        action="store_true",
        help="preserve the original database and replace current data with fake data (default: 10 days)",
    )
    actions.add_argument(
        "-r",
        "--restore",
        action="store_true",
        help="replace the current database with the saved database",
    )
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument(
        "--hours", type=_positive_integer, help="hours of fake data to generate",
    )
    duration.add_argument(
        "--days", type=_positive_integer, help="days of fake data to generate",
    )
    parser.add_argument(
        "--skipped-readings", type=_skipped_readings, metavar="X,Y",
        help="repeat X skipped, Y actual 10-minute slots backward from now (requires --generate)",
    )
    args = parser.parse_args()
    if (args.hours is not None or args.days is not None) and not args.generate:
        parser.error("--hours and --days require --generate")

    if args.skipped_readings is not None and not args.generate:
        parser.error("--skipped-readings requires --generate")

    if args.generate:
        hours = args.hours if args.hours is not None else (args.days or 10) * 24
        skipped_readings = args.skipped_readings or (0, 1)
        if skipped_readings[0] >= hours * 6 + 1:
            parser.error(
                "--skipped-readings leaves no readings; generate a longer duration or skip fewer slots"
            )

    if not args.generate and not args.restore:
        parser.print_help()
        return

    database_path, saved_path = _database_paths()
    if args.generate:
        _generate(database_path, saved_path, hours, skipped_readings)
    else:
        _restore(database_path, saved_path)


if __name__ == "__main__":
    main()
