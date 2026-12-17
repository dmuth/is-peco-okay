"""Verify the public summary against isolated SQLite storage."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from api.lib import db, stats


class StatsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "stats.sqlite"
        environment = patch.dict(os.environ, {"SQLITE_DATABASE_PATH": str(self.path)})
        environment.start()
        self.addCleanup(environment.stop)
        db.initialize_database()
        self.table = db.get_table("main")
        self.now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
        self.end_us = db.parse_timestamp_microseconds(self.now.isoformat())
        clock = patch.object(db, "get_dates", return_value={"timestamp_us": str(self.end_us)})
        clock.start()
        self.addCleanup(clock.stop)

    def add(self, seconds, customers, outages=1, **extra):
        reading = self.now + timedelta(seconds=seconds)
        # Deliberately keep collection time fixed: selection must use reading time.
        db.put_item(self.table, {
            "PecoDateTime": reading.isoformat(),
            "customers_outages": customers,
            "outages": outages,
            **extra,
        }, self.now.strftime("%Y-%m-%d %H:%M:%S"))

    def test_window_interpolation_metadata_and_most_recent_peaks(self):
        self.add(-stats.WINDOW_SECONDS - 1, 999)
        self.add(1, 999)
        self.add(-stats.WINDOW_SECONDS, 0, 9)
        self.add(-1200, 10, 1)
        self.add(-600, 30, 5)
        self.add(0, 30, 9)
        result = stats.get_stats()
        self.assertEqual(result["sample_count"], 4)
        self.assertAlmostEqual(result["customers_impacted"].pop("p5"), 1.5)
        self.assertEqual(result["customers_impacted"], {
            "mean": 17.5, "median": 20.0,
            "p95": 30.0, "min": 0, "max": 30,
            "min_timestamp": (self.end_us - stats.WINDOW_SECONDS * 1_000_000) // 1000,
            "max_timestamp": self.end_us // 1000,
        })
        self.assertNotIn("outages", result)
        self.assertNotIn("customers_outages", result)
        start_ms = (self.end_us - stats.WINDOW_SECONDS * 1_000_000) // 1000
        self.assertEqual(result["window"], {"start": start_ms, "end": self.end_us // 1000})
        self.assertEqual(result["earliest_reading"], start_ms)
        self.assertEqual(result["latest_reading"], self.end_us // 1000)
        self.assertEqual(result["generated_at"], self.end_us // 1000)
        self.assertNotIn("latest_reading_age_seconds", result)

    def test_single_reading_has_defined_percentiles(self):
        self.add(-600, 0, 0)
        result = stats.get_stats()
        self.assertEqual(result["sample_count"], 1)
        self.assertEqual(result["earliest_reading"], result["latest_reading"])
        for metric in ("mean", "p5", "median", "p95", "min", "max"):
            self.assertEqual(result["customers_impacted"][metric], 0)

    def test_repeated_extrema_use_most_recent_reading_times(self):
        self.add(-1800, 0)
        self.add(-1200, 30)
        self.add(-600, 0)
        self.add(0, 30)
        result = stats.get_stats()["customers_impacted"]
        self.assertEqual(result["min_timestamp"], self.end_us // 1000 - 600000)
        self.assertEqual(result["max_timestamp"], self.end_us // 1000)

    def test_empty_window_and_legacy_readings_have_null_statistics(self):
        self.add(-stats.WINDOW_SECONDS - 1, 100)
        self.add(-600, 100, raw={})
        result = stats.get_stats()
        self.assertEqual(result["sample_count"], 0)
        for key in ("earliest_reading", "latest_reading"):
            self.assertIsNone(result[key])
        self.assertTrue(all(value is None for value in result["customers_impacted"].values()))

    def test_storage_errors_are_not_reported_as_empty_history(self):
        with patch.object(db, "get_items_for_duration", side_effect=sqlite3.OperationalError("unavailable")):
            with self.assertRaises(sqlite3.OperationalError):
                stats.get_stats()
