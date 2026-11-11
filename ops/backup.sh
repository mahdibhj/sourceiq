#!/bin/sh
# Encrypted backup of everything that cannot be rebuilt from the repository:
# the PostgreSQL database and the uploaded media files.
#
# Runs inside the `backup` service (postgres:16-alpine — it needs pg_dump of
# the *same major version* as the server, which is exactly what that image
# guarantees). See OPERATIONS.md §2.
#
# Design notes, in the order they'll be questioned:
#
# - **Encrypted before it is written**, not after: pg_dump is piped straight
#   into openssl, so no clear-text dump ever exists on disk, not even briefly.
#   A backup is a full copy of every client's data, and the moment it leaves
#   the database it stops being covered by the database's own protections.
# - **`pg_dump -Fc`** (custom format) rather than plain SQL: it restores with
#   `pg_restore`, it is compressed, and it can be restored selectively — which
#   matters the day the reason for restoring is one dropped table.
# - **FERNET_KEY is deliberately NOT in the backup.** Every client secret in
#   the dump is encrypted with it; storing both together would make the
#   encryption ornamental. It is backed up separately, by a human, once
#   (OPERATIONS.md §2.3).
# - **The passphrase never appears in the process list** — openssl reads it
#   from a file descriptor, not from `-k` on the command line, because
#   anything on a command line is visible to every other process on the host.
set -eu

: "${POSTGRES_HOST:?}" "${POSTGRES_USER:?}" "${POSTGRES_DB:?}" "${PGPASSWORD:?}"
: "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE is required — backups are always encrypted}"
# The example value from .env.example is published in the repository: a
# backup encrypted with it is not encrypted.
case "$BACKUP_PASSPHRASE" in
    *change-me*) echo "ERROR: BACKUP_PASSPHRASE is still the .env.example value — generate a real one" >&2; exit 1 ;;
esac

BACKUP_DIR="${BACKUP_DIR:-/backups}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
db_file="$BACKUP_DIR/db-$stamp.dump.enc"
media_file="$BACKUP_DIR/media-$stamp.tar.gz.enc"

mkdir -p "$BACKUP_DIR"

# The passphrase file is created readable by its owner only, and removed on
# any exit — `set -e` used to skip the `rm` when openssl failed.
umask 077
trap 'rm -f /tmp/.pass' EXIT

encrypt() {
    # -pbkdf2 with an explicit iteration count: openssl's legacy default is a
    # single MD5 pass, which is not key derivation in any meaningful sense.
    printf '%s' "$BACKUP_PASSPHRASE" > /tmp/.pass
    openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass file:/tmp/.pass -out "$1"
    rm -f /tmp/.pass
}

echo "[$(date -u +%FT%TZ)] backing up database $POSTGRES_DB"
pg_dump -h "$POSTGRES_HOST" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-password | encrypt "$db_file"

echo "[$(date -u +%FT%TZ)] backing up media from $MEDIA_DIR"
tar -czf - -C "$MEDIA_DIR" . | encrypt "$media_file"

# Size zero means the pipeline failed silently somewhere; better to fail the
# run than to leave a file that only looks like a backup.
for f in "$db_file" "$media_file"; do
    if [ ! -s "$f" ]; then
        echo "ERROR: $f is empty — backup failed" >&2
        exit 1
    fi
done

echo "[$(date -u +%FT%TZ)] wrote:"
ls -lh "$db_file" "$media_file"

# Retention runs last, and only after the new backup is confirmed non-empty:
# deleting yesterday's copy before today's is known good is how a bad night
# becomes a lost database.
if [ "$RETENTION_DAYS" -gt 0 ]; then
    deleted=$(find "$BACKUP_DIR" -name '*.enc' -type f -mtime "+$RETENTION_DAYS" -print -delete | wc -l)
    echo "[$(date -u +%FT%TZ)] retention: removed $deleted file(s) older than $RETENTION_DAYS days"
fi

echo "[$(date -u +%FT%TZ)] done"
