"""Verify history behavior through its interface with actual temporary SQLite storage."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.responses import PlainTextResponse

from api import peco
from api.lib import db, history


class HistoryTests(unittest.TestCase):
    """Keep reading selection and trend policy observable through assembled results."""

    def setUp(self) -> None:
        """Create isolated storage and fix the clock for repeatable reading-time queries."""
        #
        # Each test owns its database path and restores environment and clock patches.
        #
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "readings.sqlite"
        environment = patch.dict(os.environ, {"SQLITE_DATABASE_PATH": str(self.path)})
        environment.start()
        self.addCleanup(environment.stop)
        self.table = db.get_table("main")
        self.now = datetime(2026, 11, 4, 13, tzinfo=timezone.utc)
        #
        # Pin wall time so inclusivity and baseline selection do not depend on runtime.
        #
        clock = patch.object(db, "get_dates", return_value={
            "timestamp": "2026-11-04 13:00:00",
            "timestamp_us": str(db.parse_timestamp_microseconds(self.now.isoformat())),
        })
        clock.start()
        self.addCleanup(clock.stop)

    def add(self, seconds: int, affected: int, **extra) -> dict:
        """Save a reading offset from the fixed clock, allowing legacy or precision overrides."""
        #
        # Store PECO and collection times together unless a test overrides PECO precision.
        #
        reading_time = self.now + timedelta(seconds=seconds)
        reading = {
            "PecoDateTime": reading_time.isoformat(),
            "customers_outages": affected,
            "outages": 1,
            **extra,
        }
        db.put_item(self.table, reading, reading_time.strftime("%Y-%m-%d %H:%M:%S"))
        return reading

    def clear(self) -> None:
        """Clear status readings between policy cases without changing the schema."""
        #
        # Commit fixture cleanup before the next history query opens its own connection.
        #
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("DELETE FROM main_records")

    def test_history_window_does_not_limit_trend_baselines(self) -> None:
        """Keep all trend periods available even when only the current reading is displayed."""
        #
        # Baselines lie outside the one-second visible window but within retention.
        #
        self.add(-86400, 200)
        self.add(-10800, 1000)
        self.add(-3600, 1900)
        self.add(0, 2000)
        result = history.get_recent(1)
        self.assertEqual(len(result["recent"]), 1)
        self.assertEqual(result["current"], result["recent"][0])
        self.assertEqual(result["current"]["status"], "green")
        self.assertEqual(result["trends"], {
            "1hour": {"num": 100, "direction": "up", "status": "yellow"},
            "3hour": {"num": 1000, "direction": "up", "status": "yellow"},
            "24hour": {"num": 1800, "direction": "up", "status": "yellow"},
        })
        self.assertEqual(result["debug"], {
            "len": 1, "start": "2026-11-04 13:00:00", "end": "2026-11-04 13:00:00",
        })

    def test_current_status_thresholds(self) -> None:
        """Check both sides of the inclusive current-status color cutoffs."""
        #
        # Each case isolates a threshold so another reading cannot become current.
        #
        for count, expected in ((9999, "green"), (10000, "yellow"), (49999, "yellow"), (50000, "red")):
            with self.subTest(count=count):
                self.clear()
                self.add(0, count)
                self.assertEqual(history.get_recent(1)["current"]["status"], expected)

    def test_trend_thresholds_and_zero_direction(self) -> None:
        """Preserve each period's neutral band, inclusive cutoffs, and zero-change direction."""
        #
        # Exercise each policy through real baseline selection, not private helpers.
        # Subtests pair a fresh reading set with each expected status and direction.
        #
        for key, seconds, yellow, red in (
            ("1hour", 3600, 100, 10000),
            ("3hour", 10800, 300, 30000),
            ("24hour", 86400, 1000, 50000),
        ):
            for difference, expected in ((-1, "green"), (0, "green"), (yellow-1, ""), (yellow, "yellow"), (red-1, "yellow"), (red, "red")):
                with self.subTest(period=key, difference=difference):
                    self.clear()
                    self.add(-seconds, 100000-difference)
                    self.add(0, 100000)
                    self.assertEqual(history.get_recent(1)["trends"][key], {
                        "num": difference, "status": expected,
                        "direction": "up" if difference > 0 else "down",
                    })

    def test_baseline_tolerances_are_inclusive_and_missing_trends_are_omitted(self) -> None:
        """Check both edges of every baseline tolerance and omit unavailable trends."""
        #
        # Test exact and just-outside tolerances on both sides of every period target.
        # Each nested case rebuilds storage so baseline candidates cannot overlap.
        #
        for key, seconds, tolerance in (("1hour", 3600, 600), ("3hour", 10800, 1200), ("24hour", 86400, 600)):
            for offset in (-tolerance-1, -tolerance, tolerance, tolerance+1):
                with self.subTest(period=key, offset=offset):
                    self.clear()
                    self.add(-seconds+offset, 1)
                    self.add(0, 2)
                    trends = history.get_recent(1)["trends"]
                    self.assertEqual(key in trends, abs(offset) <= tolerance)
        #
        # A current reading alone must produce no fabricated baseline trends.
        #
        self.clear()
        self.add(0, 2)
        self.assertEqual(history.get_recent(1)["trends"], {})

    def test_equal_distance_prefers_earlier_reading_then_latest_insert(self) -> None:
        """Retain nearest-reading tie-breaking through the assembled trend result."""
        #
        # Equal-distance candidates prefer earlier time, then the last duplicate insert.
        #
        self.add(-3600-60, 20)
        self.add(-3600+60, 10)
        self.add(-3600-60, 30)
        self.add(0, 100)
        self.assertEqual(history.get_recent(1)["trends"]["1hour"]["num"], 70)

    def test_nanosecond_readings_preserve_precision_and_inclusive_window(self) -> None:
        """Truncate timestamps only for lookup, retaining the original timestamp in output."""
        #
        # PECO nanoseconds normalize to microseconds for the inclusive history query.
        #
        self.add(-3600, 10, PecoDateTime="2026-11-04T12:00:00.123456789Z")
        self.add(0, 20, PecoDateTime="2026-11-04T13:00:00.123456789Z")
        #
        # Place the clock exactly at the normalized current reading's upper edge.
        #
        with patch.object(db, "get_dates", return_value={"timestamp_us": str(db.parse_timestamp_microseconds("2026-11-04T13:00:00.123456Z"))}):
            result = history.get_recent(3600)
        self.assertEqual(len(result["recent"]), 2)
        self.assertEqual(result["trends"]["1hour"]["num"], 10)
        self.assertEqual(result["current"]["PecoDateTime"], "2026-11-04T13:00:00.123456789Z")

    def test_older_legacy_rows_are_skipped_but_debug_count_includes_them(self) -> None:
        """Keep legacy filtering separate from the original query count in debug metadata."""
        #
        # The skipped middle record still contributes to debug.len, preserving output.
        #
        self.add(-60, 10)
        self.add(-30, 15, raw={})
        self.add(0, 20)
        result = history.get_recent(60)
        self.assertEqual([item["customers_outages"] for item in result["recent"]], [20, 10])
        self.assertEqual(result["debug"], {
            "len": 3, "start": "2026-11-04 13:00:00", "end": "2026-11-04 12:59:00",
        })

    def test_route_preserves_empty_and_legacy_error_responses(self) -> None:
        """Keep HTTP status and error text stable for unavailable history."""
        #
        # Exercise both failure messages through the route's HTTP translation.
        #
        for legacy, expected in ((False, "Did not find any results from our database query."), (True, "First result was in old format and is unusable. Wait for cron to run.")):
            with self.subTest(legacy=legacy):
                #
                # The second case replaces empty history with an unusable current row.
                #
                if legacy:
                    self.add(0, 20, raw={})
                result = peco.get_status_recent("60")
                self.assertIsInstance(result, PlainTextResponse)
                self.assertEqual(result.status_code, 500)
                self.assertEqual(result.body.decode(), expected)

    def test_route_preserves_input_errors(self) -> None:
        """Keep retired and invalid query parameters as HTTP validation failures."""
        #
        # These request errors must be rejected before history assembly runs.
        #
        for arguments in ({"num": "5"}, {"seconds": "0"}, {"seconds": "2592001"}, {"seconds": "invalid"}):
            with self.subTest(arguments=arguments):
                self.assertEqual(peco.get_status_recent(**arguments).status_code, 422)

    def test_longer_views_include_boundary_readings_and_available_history(self) -> None:
        """Serve rolling 14/30-day windows without requiring a full window of data."""
        self.add(-30 * 86400 - 1, 1)
        self.add(-30 * 86400, 2)
        self.add(-14 * 86400, 3)
        self.add(0, 4)
        for days, expected in ((14, [4, 3]), (30, [4, 3, 2])):
            with self.subTest(days=days):
                result = peco.get_status_recent(str(days * 86400))
                self.assertIsInstance(result, dict)
                self.assertEqual(
                    [reading["customers_outages"] for reading in result["recent"]],
                    expected,
                )

        self.clear()
        self.add(-18 * 86400, 5)
        self.add(0, 6)
        result = peco.get_status_recent(str(30 * 86400))
        self.assertIsInstance(result, dict)
        self.assertEqual(len(result["recent"]), 2)
