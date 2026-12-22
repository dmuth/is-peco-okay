#!/bin/bash
# 
# Restore our database from S3
#

# Errors are fatal
set -e

#
# Resolve application-relative paths from the repository root.
#
pushd "$(dirname "$0")/.." > /dev/null

# Load environment variables and make them exportable
if test "${UV_PROJECT_ENVIRONMENT}" != "/app/.venv"
then

    if test "${PECO_BACKUPS_S3_PREFIX}" 
    then
        PECO_BACKUPS_S3_PREFIX_SAVE=${PECO_BACKUPS_S3_PREFIX}
    fi

    echo "# Local environment detected, loading env file"
    set -a
    source ./env
    set +a

    if test "${PECO_BACKUPS_S3_PREFIX_SAVE}"
    then
        echo "# "
        echo "# Variable PECO_BACKUPS_S3_PREFIX was previously set to ${PECO_BACKUPS_S3_PREFIX_SAVE}, using that..."
        echo "# "
        PECO_BACKUPS_S3_PREFIX=${PECO_BACKUPS_S3_PREFIX_SAVE}
    fi
fi

function now_ms() {
    python3 -c 'import time; print(time.monotonic_ns() // 1_000_000)'
}

#
# Reject incomplete configuration before creating or transferring backup files.
#
if [[ -z "${PECO_DB_PATH:-}" || "${PECO_BACKUPS_S3_PREFIX:-}" != s3://* ]]; then
    echo "# Restore requires PECO_DB_PATH and an S3 PECO_BACKUPS_S3_PREFIX." >&2
    exit 1
fi
mkdir -p "$(dirname "$PECO_DB_PATH")"

# Append a slash if it wasn't there.
S3_PREFIX="${PECO_BACKUPS_S3_PREFIX%/}/"

#
# List candidates beneath the configured S3 prefix.
#
START_MS=$(now_ms)
echo "# Getting the latest database backup from ${S3_PREFIX}..."
S3_LISTING=$(AWS_EC2_METADATA_DISABLED=true aws s3 ls "$S3_PREFIX" --recursive)
TOTAL_MS=$(( $(now_ms) - START_MS ))
TOTAL_SEC=$(printf '%d.%03d' "$((TOTAL_MS / 1000))" "$((TOTAL_MS % 1000))")
echo "# Got listing from ${S3_PREFIX} in ${TOTAL_SEC} sec"

#
# Accept only timestamped direct children; lexical ordering selects the latest UTC name.
#
S3_LOCATION="${S3_PREFIX#s3://}"
S3_KEY_PREFIX="${S3_LOCATION#*/}"
[[ "$S3_LOCATION" == */* ]] || S3_KEY_PREFIX=""
LATEST_OBJECT=$(printf '%s\n' "$S3_LISTING" | awk -v prefix="$S3_KEY_PREFIX" '
    { key=$4; if (prefix != "" && index(key, prefix) == 1) key=substr(key, length(prefix)+1);
      if (key ~ /^db-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]\.gz$/) print key }
' | sort | tail -n 1)
#
# Fail before downloading when no recognized backup is available.
#
if [[ -z "$LATEST_OBJECT" ]]; then
    echo "No database backups found under ${S3_PREFIX}." >&2
    exit 1
fi

# Strip the path from the object then make a full S3 path to the object
LATEST_OBJECT="${LATEST_OBJECT##*/}"
S3_PATH="${S3_PREFIX}${LATEST_OBJECT}"

#
# Remove the temporary download on success and on any subsequent failure.
#
DATABASE_BACKUP=$(mktemp "${PECO_DB_PATH}.backup.XXXXXX")
trap 'rm -f "$DATABASE_BACKUP"' EXIT

echo "# Downloading database from ${S3_PATH} to ${PECO_DB_PATH}..."
START_MS=$(now_ms)
AWS_EC2_METADATA_DISABLED=true aws s3 cp "${S3_PATH}" "$DATABASE_BACKUP"
TOTAL_MS=$(( $(now_ms) - START_MS ))
TOTAL_SEC=$(printf '%d.%03d' "$((TOTAL_MS / 1000))" "$((TOTAL_MS % 1000))")
echo "# Downloaded ${DATABASE_BACKUP} in ${TOTAL_SEC} sec"

#
# Validate and install through the offline SQLite lifecycle helper; database users must be stopped.
#
START_MS=$(now_ms)
uv run python -m api.lib.sqlite_lifecycle restore "$DATABASE_BACKUP" "$PECO_DB_PATH"
TOTAL_MS=$(( $(now_ms) - START_MS ))
TOTAL_SEC=$(printf '%d.%03d' "$((TOTAL_MS / 1000))" "$((TOTAL_MS % 1000))")
echo "# Validated and restored database in ${TOTAL_SEC} sec"

echo "# OK: Database restored from ${S3_PATH}"
