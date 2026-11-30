"""Assemble outage history and reading-time trends independently of HTTP transport."""

from . import db


#
# Keep each period's lookback seconds, tolerance seconds, and yellow/red increase
# thresholds together. These preserve the existing one-, three-, and 24-hour policy.
#
_TREND_PERIODS = (
    ("1hour", 3600, 600, 100, 10000),
    ("3hour", 10800, 1200, 300, 30000),
    ("24hour", 86400, 600, 1000, 50000),
)


class HistoryUnavailable(Exception):
    """Signal unavailable or legacy history with a caller-facing error message."""

    pass


def get_recent(duration_seconds: int) -> dict:
    """Return current status, recent readings, trends, and collection-time metadata.

    Read SQLite using the current UTC clock and a positive duration in seconds.
    Raise HistoryUnavailable for empty history or an unusable first record;
    storage failures and invalid durations propagate to the caller.
    """
    #
    # Select the visible window by PECO reading time rather than collection time.
    # Resolve storage and the clock here so callers need no table or time choreography.
    #
    table = db.get_table("main")
    dates = db.get_dates()
    items = db.get_items_for_duration(table, int(dates["timestamp_us"]), duration_seconds)
    #
    # Preserve the existing unavailable-history message for an empty result.
    #
    if type(items) is not list or not items:
        print(f"ERROR: Bad repsonse: {items}")
        raise HistoryUnavailable("Did not find any results from our database query.")
    #
    # A malformed first record cannot supply the current status.
    #
    if type(items[0]) is not dict:
        print(f"ERROR: Bad item: {items[0]}")
        raise HistoryUnavailable("Item is not a dictonary.")
    #
    # Reject a legacy current record rather than silently presenting an older one.
    #
    if "raw" in items[0]:
        print("ERROR: First row has 'raw' key, which means it is in the old style and not usable.  Bailing out!")
        raise HistoryUnavailable(
            "First result was in old format and is unusable. Wait for cron to run."
        )
    #
    # Older legacy records are omitted without changing the underlying query count.
    # Convert retained numeric values for the response as the route previously did.
    #
    stats = []
    for row in items:
        if "raw" in row:
            continue
        stats.append(db.convert_decimals_to_ints(row))
    #
    # Query order makes the newest reading current. Preserve its shared position
    # in recent, including its status color, and retain collection-time debug fields.
    #
    current = stats[0]
    current["status"] = _current_status(int(current["customers_outages"]))
    return {
        "current": current,
        "recent": stats,
        "trends": _get_trends(table, current),
        "debug": {
            "len": len(items),
            "start": stats[0]["timestamp"],
            "end": stats[-1]["timestamp"],
        },
    }


def _get_trends(table: db.SQLiteTable, current: dict) -> dict:
    """Build available trends relative to the current PECO reading, not wall time."""
    #
    # Reading timestamps are indexed in microseconds; period lengths are seconds.
    #
    results = {}
    current_timestamp = db.parse_timestamp_microseconds(current["PecoDateTime"])
    #
    # Search the full retained history independently of the visible window.
    # SQLite chooses the closest baseline, then the earlier time and latest insert.
    #
    for key, seconds, tolerance_seconds, yellow, red in _TREND_PERIODS:
        baseline = db.get_item_near_reading_time(
            table, current_timestamp - seconds * 1_000_000, tolerance_seconds
        )
        #
        # Omit a trend with no baseline inside its inclusive tolerance.
        #
        if baseline is None:
            continue
        #
        # Preserve the established response convention: zero points down but is green.
        # Positive increases use the period's thresholds; small ones remain uncolored.
        #
        difference = int(current["customers_outages"]) - int(baseline["customers_outages"])
        results[key] = {
            "num": difference,
            "direction": "up" if difference > 0 else "down",
            "status": _trend_status(difference, yellow, red),
        }
    return results


def _current_status(count: int) -> str:
    """Color affected-customer counts at the existing 10,000 and 50,000 cutoffs."""
    #
    # Current status has no neutral band; both thresholds are lower-inclusive.
    #
    if count < 10000:
        return "green"
    if count < 50000:
        return "yellow"
    return "red"


def _trend_status(difference: int, yellow: int, red: int) -> str:
    """Color customer-count changes, retaining the neutral band below yellow."""
    #
    # Stable or improving counts are green. Increasing counts become yellow or
    # red at inclusive thresholds, while smaller increases retain the default color.
    #
    if difference <= 0:
        return "green"
    if difference >= red:
        return "red"
    if difference >= yellow:
        return "yellow"
    return ""
