
# Is PECO Okay?

Text-based low-bandwidth website for real-time information on the Philadelphia Power Grid.
View on the web at [https://www.IsPecoOkay.com/](https://www.ispecookay.com/).

## Development

### Prerequisites

Make sure Hugo and Sass are installed:

``` bash
brew tap dart-lang/dart
brew trust dart-lang/dart
brew install sass/sass/sass
brew install hugo
```

### Setup

The default development interpreter is Python 3.14, selected by `.python-version`.

``` bash
# Set up the Python 3.14 environment from pyproject.toml and uv.lock.
uv sync
```

### Unit Tests

Run the unit tests with:

``` bash
uv run python -m unittest discover -s tests -v
```

### Actual Development

``` bash
# Set up our Env
cp env.sample env
vim env

#
# Optionally restore the database if you were working on it before
#
PECO_BACKUPS_S3_PREFIX=s3://dmuth-peco/prod ./bin/restore-db.sh 

# Build the website, then run FastAPI.  The site and API share port 8000.
./bin/build-site.sh && ./bin/app-run.sh

#
# Start the cron script to fetch new records, purge old records, and
# periodically backup the database.
#
export PECO_BACKUP_IMMEDIATE=1
./bin/cron.sh

# Test the website and API
curl localhost:8000/
curl localhost:8000/about/
curl localhost:8000/api/current
curl localhost:8000/api/recent
curl localhost:8000/version
```

### Cleaning Up Bad Data

Sometimes we get bad data from PECO, such as crazy outage numbers, and we need to clean that up.  This can be done by setting is `is_bad` flag.

``` sql

-- Find some bad records
SELECT id, is_bad, timestamp, json_extract(data, '$.customers_outages') AS customers FROM main_records 
WHERE customers > 500000 
ORDER BY timestamp desc

-- Set the is_bad field 1 on those records
UPDATE main_records SET is_bad=1 WHERE id IN(
  SELECT id from (SELECT id, is_bad, timestamp, json_extract(data, '$.customers_outages') AS customers FROM main_records WHERE customers > 500000 ORDER BY timestamp desc)
  );
```

### API Endpoints

Application data endpoints share the `/api` router prefix. Add future data
endpoints to this router; `/version` remains a separate top-level endpoint.

| Endpoint | Description |
| --- | --- |
| `GET /api/current` | Latest saved outage status. |
| `GET /api/stats` | Sample-based outage statistics for the fixed rolling last 30 days. |
| `GET /api/recent?seconds=3600` | Recent statuses and calculated trends. Defaults to 3,600 seconds; accepts 1–2,592,000 seconds (30 days). |
| `GET /version` | Application version as plain text. |

The former `/peco` and `/peco/recent` routes have been removed. The `num`
parameter is retired; passing it to `/api/recent` returns HTTP 422, as does an
invalid `seconds` value. Unavailable status/history returns HTTP 500.
Interactive API documentation is available at `/docs` and `/redoc`, with the
OpenAPI schema at `/openapi.json`.

### Data Storage

The SQLite database stores each record's UTC collection time in a `timestamp`
column and assigns an auto-incrementing `id`. Main status records also store
PECO's reading time in an indexed `reading_timestamp` column. History windows
and trend baselines use that reading time. The purge command retains main status
records for 31 days (providing headroom for a 30-day view) and raw archive
records for 365 days. Configure these periods with `PECO_DB_MAIN_DAYS`
(default 31) and `PECO_DB_ARCHIVE_DAYS` (default 365).
The collector checks the latest status and saves its status/archive pair in one
SQLite write transaction. If either insert fails, both roll back so the next
collection can retry. A reading is skipped only when its `PecoDateTime` string
exactly matches the latest saved status; historical deduplication and repair of
previously missing archive records are not performed.

The database schema is created on first run and is not upgraded in place; when
changing the schema before deployment, start with a fresh database.

### Statistics

`/stats/` displays the 30-day summary using the same responsive stat cards as the
home page. It fetches `/api/stats` once per page load, without automatic refresh.
The endpoint uses the indexed PECO reading-time window, inclusive at both ends,
and calculates statistics in Python without changing the database schema.

The response contains `window.start`, `window.end`, `generated_at`,
`earliest_reading`, and `latest_reading` as Unix milliseconds, plus `sample_count`. The `customers_impacted`
object contains `mean`, `p5`, `median`, `p95`, `min`, `max`, and
`min_timestamp` / `max_timestamp` (the most recent readings at each extreme, in
Unix milliseconds). The page shows these dates alongside the min/max values.
Percentiles linearly interpolate sorted samples at index `(n - 1) * p`.
The API preserves numeric precision; the page displays averages and percentiles
to two decimal places, and min/max as integers.

Every recorded sample has equal weight. Gaps are not filled, no exact coverage
percentage is inferred, and legacy payloads containing `raw` are excluded from
both the sample count and statistics. An empty window returns HTTP 200 with zero
samples and null statistics and reading timestamps. Storage failures remain
server errors. These summaries do not measure unique customers or outage durations.

### History and Trends

`api/lib/history.py` assembles recent readings, current status, trend baselines,
and debug metadata. The route in `api/peco.py` validates request parameters and
translates unavailable history into the existing HTTP error responses.
History windows use PECO reading time; trend baselines are selected independently
of the displayed window. Existing baseline tolerances and status thresholds are
kept together in the history module. A missing baseline omits that trend.

The history response includes `window.start` and `window.end` as Unix milliseconds,
plus `window.previous`, the last retained reading strictly before the window (or
`null`). That predecessor is context only; `recent` contains only readings inside
the window. When all readings are older than the window, the response still supplies
`current`, with an empty `recent` and null debug start/end timestamps. A database
with no usable current reading still produces an error.

The chart spaces readings by elapsed time and breaks both lines across gaps over
20 minutes. Gray shading labeled “No fresh data” runs from the last reading plus
20 minutes to recovery or the window's end, clipped to the selected window.
Pre-window context preserves leading gaps and entirely stale views. Missing points
exist only in browser memory; no placeholder database records are written.

Run the chart regression tests with `node --test tests/test_graph.cjs`.
Run the statistics display tests with `node --test tests/test_stats.cjs`.

### History Range Selector

A labeled native dropdown below the history section offers 3, 6, 12, and 24
hours, and 3, 7, 14, and 30 days on both mobile and desktop. Selecting a range
navigates immediately using the existing `?hours=` URLs; the default remains
three hours. The control displays the selected range, including custom hour
values from existing URLs. The frontend and API allow windows up to 30 days.

Main-table retention defaults to 31 days, providing a day of headroom for the
longest view. Longer views preserve every reading without aggregation, which
could hide brief outage spikes. In practice, readings arrive about ten minutes
apart, giving roughly 4,320 readings in a 30-day window.

When fewer days of history are available than requested, the view shows the
available readings within the selected window without a coverage message or
archive backfill. The selected range continues to show the requested duration.

### Previewing with Fake Data

Running the fake-data script without arguments prints its help. To temporarily
replace the database with 10 days of randomized sample readings, run:

``` bash
uv run python bin/fake-data.py -g
```

Generation defaults to 10 days. Specify a positive whole number of hours or days
with `--hours` or `--days` (these options cannot be combined):

```bash
uv run python bin/fake-data.py -g --hours 6
uv run python bin/fake-data.py -g --days 3
```

Readings use ten-minute slots, including both ends of the requested period.
To generate gaps, use `--skipped-readings X,Y`: starting at the newest slot,
skip X slots, keep Y slots, and repeat backward through the requested duration.
X must be zero or greater; Y must be at least one. The option requires `--generate`.

For a six-hour dataset with the entire last three hours empty:

```bash
uv run python bin/fake-data.py -g --hours 6 --skipped-readings 19,100
```

The newest retained reading is 190 minutes old. Skipping 18 slots instead would
leave a reading exactly at the three-hour boundary. To alternate six missing slots
with three retained readings, use `--skipped-readings 6,3`. Use `0,1` (or omit the
option) for uninterrupted readings. Skipped slots create no database records and
leave the existing random value generation between retained readings unchanged.
A pattern that leaves no readings is rejected before touching the database;
generate a longer duration or skip fewer slots.

Stop the application and collector before generating or restoring fake data.
Replacement requires exclusive database access; detected SQLite contention causes
the command to fail. An idle open connection cannot always be detected, so the
stopped-process requirement is mandatory.

This snapshots the current database to `db.sqlite-saved` (or appends `-saved` to
the configured `SQLITE_DATABASE_PATH`) before installing the staged sample database.
Each reading changes by no more than 10 outages and 100 customers affected
compared with the previous reading.
Restore the original database with:

``` bash
uv run python bin/fake-data.py -r
```

The long options `--generate` and `--restore` are also available. Run the
application with the same `SQLITE_DATABASE_PATH` setting used for generating
or restoring data. Run `-g` again to replace the current fake dataset, optionally
with a different duration. Repeated generation preserves the existing saved
original; `-r` still restores the database from before the first generation.

### Working with Web Content

The HTML, JavaScript, and CSS are static files generated by [Hugo](https://gohugo.io/).
Hugo must build the site before FastAPI starts; FastAPI serves the generated files
from `hugo/public/` at `/`, alongside the API routes. The generated directory is
git-ignored, so build it locally before starting the application:

``` bash
./bin/build-site.sh
```

Hugo uses the production base URL (`https://www.ispecookay.com/`) so generated
metadata, canonical links, and sitemap URLs point to the public site. The local
app is still available at `http://127.0.0.1:8000/`.
Hugo directory pages (such as `/about/`) are served directly by FastAPI.

### Running with Docker

Build the Hugo site and Docker image with:

``` bash
./bin/docker-build.sh
```

Run the application with:

``` bash
./bin/docker-run.sh
```

The image includes the AWS CLI used by the scheduled S3 database backups.
Docker loads environment variables from the repository's `env` file, including
`PECO_BACKUPS_S3_PREFIX`.

On normal startup, the container requires this setting and restores the most
recent compressed database backup from that S3 prefix to
`/app/${SQLITE_DATABASE_PATH}` (or `/app/db.sqlite` if the database path is unset).

The container serves the site and API on port 8000. SQLite data is stored in the
`peco-outage-data` Docker volume. To open a shell in the image instead of starting the application, pass a command:

``` bash
./bin/docker-run.sh bash
```

Additionally, the container contains a copy of `bin/cron.sh` which is run in the background and does the following things:

- Fetches new outage data from PECO, every 60 seconds.
  - PECO writes new stats once every 10 minutes, so this should be sufficient,
- Purges old records from the database, every 60 minutes
- Backs up the database to S3, every 5 minutes

The reason for the frequent backups is so that if the container is killed and a new one is started, it will pull down the latest backup and no outage data will be missed.
Backups use SQLite's online backup mechanism before gzip compression, including
committed WAL records while the application remains running. Backup, startup
restore, and fake-data replacement share `api/lib/sqlite_lifecycle.py`.
Restore accepts only `db-YYYYMMDDTHHMMSS.gz` objects directly under the configured
S3 prefix, ordered by filename. Snapshots must pass SQLite integrity checks and
contain the expected outage tables and columns; incompatible schemas are rejected,
not migrated. A failed download, validation, or replacement preserves the existing
database and returns failure. Stop the application and collector before manually
running `bin/restore-db.sh`; startup restore already precedes both processes.

After a backup uploads successfully, older backups are pruned so that only the
final backup from each previous UTC day is retained. Only the 10 most recent
backups from the current UTC day are kept; change `BACKUPS_TO_KEEP_TODAY` near
the top of `bin/backup-db.sh` to adjust this limit.
Run `./bin/backup-db.sh --dry-run` to print the planned backup and pruning
actions without compressing, uploading, or deleting files.

### Reverse proxy client IPs

When running behind a reverse proxy, set `TRUST_PROXY=1` so the app launcher
enables Uvicorn's proxy-header handling. The Fly deployment already sets this.
Uvicorn then uses `X-Forwarded-For` for `request.client.host` and its access
logs, but only when the connection comes from a trusted source.

`FORWARDED_ALLOW_IPS` can be set to a comma-separated list of trusted proxy IPs
or networks. If it is unset while `TRUST_PROXY=1`, the launcher uses `*`, which
trusts forwarded headers from any peer that can reach the app. Use that default
only when the app is reachable exclusively through your trusted proxy; otherwise
set `FORWARDED_ALLOW_IPS` to the proxy's addresses to prevent clients from
spoofing their logged IP.

## FAQ

### Q: What happened to Serverless?

A: Serverless was a neat idea when I first the launched the site, but I just found it too frustrating to work with.  I eventually felt it would be best to Dockerize the website as that would make it easier to work on the website and push deployments.
