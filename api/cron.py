import logging

from .lib import db, peco


logger = logging.getLogger(__name__)


#
# Our entrypoint to the cron functionality.
#
def main():
    db.initialize_database()

    #
    # Grab collection time and stats.
    #
    dates = db.get_dates()
    stats, url = peco.get_stats()

    data = {}

    # Note the time that PECO puton the update
    data["PecoDateTime"] = stats["date"]

    data["customers"] = int(stats["total_customers"])
    data["customers_outages"] = int(stats["total_customers_outage"])
    data["outages"] = int(stats["total_outages"])
    #
    # Calculate our own percent, to three decimal places.
    #
    pct_outage = ( stats["total_customers_outage"] / stats["total_customers"] * 100 )
    pct_active = f"{ (100 - pct_outage):.3f}"
    data["customers_active_percent"] = pct_active

    #
    # Persist the normalized status and raw response as one transaction, using
    # the same collection timestamp for both records.
    #
    saved = db.save_reading(
        data, {"url": url, "stats": stats}, dates["timestamp"]
    )
    #
    # Stop quietly when the latest stored status has the same PECO timestamp.
    #
    if not saved:
        logger.info(
            "PecoDateTime of %s matches. This result is not new, stopping now.",
            data["PecoDateTime"],
        )
        return None

    logger.info(f"Got result from PECO: {data}")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
    )
    main()
