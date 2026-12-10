"""Sample-based summaries of the fixed rolling 30-day reading window."""

from math import floor
from statistics import fmean

from . import db


WINDOW_SECONDS = 30 * 86400


def _percentile(values: list[int], fraction: float) -> float:
    """Interpolate between sorted samples at index (n - 1) * fraction."""
    position = (len(values) - 1) * fraction
    lower = floor(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def _summarize(items: list[dict]) -> dict:
    values = sorted(int(item["customers_outages"]) for item in items)
    if not values:
        return dict.fromkeys(("mean", "p5", "median", "p95", "min", "max", "min_timestamp", "max_timestamp"))
    # The indexed query orders readings newest first, resolving repeated minima and maxima.
    minimum = next(item for item in items if int(item["customers_outages"]) == values[0])
    peak = next(item for item in items if int(item["customers_outages"]) == values[-1])
    return {
        "mean": fmean(values),
        "p5": _percentile(values, 0.05),
        "median": _percentile(values, 0.5),
        "p95": _percentile(values, 0.95),
        "min": values[0],
        "max": values[-1],
        "min_timestamp": db.parse_timestamp_microseconds(minimum["PecoDateTime"]) // 1000,
        "max_timestamp": db.parse_timestamp_microseconds(peak["PecoDateTime"]) // 1000,
    }


def get_stats() -> dict:
    """Return numeric aggregates and Unix-millisecond timestamps; storage errors propagate."""
    end_us = int(db.get_dates()["timestamp_us"])
    items = db.get_items_for_duration(db.get_table("main"), end_us, WINDOW_SECONDS)
    # Match history's handling of unusable legacy payloads, excluding them from counts.
    items = [item for item in items if "raw" not in item]
    latest_us = db.parse_timestamp_microseconds(items[0]["PecoDateTime"]) if items else None
    earliest_us = db.parse_timestamp_microseconds(items[-1]["PecoDateTime"]) if items else None
    return {
        "window": {"start": (end_us - WINDOW_SECONDS * 1_000_000) // 1000, "end": end_us // 1000},
        "generated_at": end_us // 1000,
        "sample_count": len(items),
        "earliest_reading": earliest_us // 1000 if earliest_us is not None else None,
        "latest_reading": latest_us // 1000 if latest_us is not None else None,
        "customers_impacted": _summarize(items),
    }
