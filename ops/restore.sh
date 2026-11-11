#!/bin/sh
# Restores an encrypted backup produced by backup.sh.
#
#   restore.sh <db-backup.enc> [target-database]
#
# The second argument defaults to a **scratch** database name, not the live
# one. That default is the whole safety design of this script: the common case
# is the quarterly restore *test* (OPERATIONS.md §2.4), and a test that
# defaults to overwriting production is a test nobody runs twice. Restoring
# over the live database is possible, but it has to be typed out, and the
# script asks for RESTORE_CONFIRM=yes-overwrite-<dbname> before doing it.
set -eu

: "${POSTGRES_HOST:?}" "${POSTGRES_USER:?}" "${POSTGRES_DB:?}" "${PGPASSWORD:?}"
: "${BACKUP_PASSPHRASE:?}"

archive="${1:?usage: restore.sh <db-backup.enc> [target-database]}"
target="${2:-restore_check}"

if [ ! -s "$archive" ]; then
    echo "ERROR: $archive is missing or empty" >&2
    exit 1
fi

if [ "$target" = "$POSTGRES_DB" ] && [ "${RESTORE_CONFIRM:-}" != "yes-overwrite-$POSTGRES_DB" ]; then
    cat >&2 <<EOF
Refusing to restore over the live database "$POSTGRES_DB".

This drops every table it restores, so a mistake here is not recoverable by
retrying. If that is genuinely what you want, re-run with:

    RESTORE_CONFIRM=yes-overwrite-$POSTGRES_DB restore.sh "$archive" "$POSTGRES_DB"

To verify a backup instead, omit the target: it restores into "restore_check",
which this script creates and which nothing else uses.
EOF
    exit 1
fi

started=$(date -u +%s)
echo "[$(date -u +%FT%TZ)] restoring $archive into database $target"

if [ "$target" != "$POSTGRES_DB" ]; then
    psql -h "$POSTGRES_HOST" -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 \
        -c "DROP DATABASE IF EXISTS \"$target\";" -c "CREATE DATABASE \"$target\";"
fi

printf '%s' "$BACKUP_PASSPHRASE" > /tmp/.pass
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:/tmp/.pass -in "$archive" \
    | pg_restore -h "$POSTGRES_HOST" -U "$POSTGRES_USER" -d "$target" --clean --if-exists --no-owner --no-password
rc=$?
rm -f /tmp/.pass
[ $rc -eq 0 ] || exit $rc

finished=$(date -u +%s)
echo "[$(date -u +%FT%TZ)] restore finished in $((finished - started))s"

# A restore that "succeeded" but produced an empty schema is the failure mode
# worth catching, so the script ends by counting what it actually created.
psql -h "$POSTGRES_HOST" -U "$POSTGRES_USER" -d "$target" -At -c \
    "SELECT 'tables restored: ' || count(*) FROM information_schema.tables WHERE table_schema = 'public';"
