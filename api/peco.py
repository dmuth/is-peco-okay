
from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from .lib import db, history, stats


router = APIRouter(prefix="/api")


@router.get("/stats")
def get_stats() -> dict:
    """Summarize recorded outage samples over the last 30 days."""
    return stats.get_stats()


@router.get("/current", response_model=None)
def get_status() -> dict | PlainTextResponse:
    """Return the most recent saved status record."""

    table = db.get_table("main")
    item = db.get_latest_item(table)
    if item is None:
        return PlainTextResponse(
            "Did not find any results from our database query.",
            status_code=500,
        )
    return db.convert_decimals_to_ints(item)


def parse_args_recent(seconds: str | None) -> int:
    """Parse the requested history window, capped at 30 days."""

    if seconds is None:
        return 3600
    duration_seconds = int(seconds)

    if duration_seconds < 1 or duration_seconds > 2592000:
        error_string = f"Acceptable values are between 1 and 2592000 seconds, inclusive. {duration_seconds} is out of bounds."
        raise ValueError(error_string)

    return duration_seconds


@router.get("/recent", response_model=None)
def get_status_recent(
    seconds: str | None = None,
    num: str | None = None,
) -> dict | PlainTextResponse:
    """Return recent statuses and their calculated trends."""

    #
    # Reject the retired record-count parameter before interpreting a time window.
    #
    if num is not None:
        return PlainTextResponse(
            "The num parameter has been replaced by seconds.",
            status_code=422,
        )

    #
    # Keep request parsing and its existing validation responses at the HTTP seam.
    #
    try:
        duration_seconds = parse_args_recent(seconds)

    except ValueError as e:
        return PlainTextResponse(str(e), status_code=422)

    #
    # Translate only expected history failures; unexpected storage errors propagate.
    # Assembly and temporal policy remain behind the history module's interface.
    #
    try:
        return history.get_recent(duration_seconds)
    except history.HistoryUnavailable as e:
        return PlainTextResponse(str(e), status_code=500)
