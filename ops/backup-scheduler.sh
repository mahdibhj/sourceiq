#!/bin/sh
# Runs backup.sh once a day at BACKUP_HOUR (UTC), forever.
#
# A sleep loop rather than cron: the whole schedule is one arithmetic
# expression that anyone can read, there is no second log destination to go
# looking in, and the container's own logs are the run history — which is
# precisely the evidence a security review asks for. The trade-off is that a
# restart resets the timer, and the recomputation below makes that harmless:
# the delay is always measured to the *next* occurrence of the hour, never a
# fixed 24h from boot.
set -eu

BACKUP_HOUR="${BACKUP_HOUR:-2}"

if [ "${BACKUP_ON_START:-false}" = "true" ]; then
    echo "[scheduler] BACKUP_ON_START=true — running one backup now"
    /ops/backup.sh || echo "[scheduler] backup failed; staying up for the next run" >&2
fi

while true; do
    now_h=$(date -u +%H)
    now_m=$(date -u +%M)
    now_s=$(date -u +%S)
    # Strip leading zeros: `08` is an invalid octal literal to the shell.
    now_seconds=$(( ${now_h#0} * 3600 + ${now_m#0} * 60 + ${now_s#0} ))
    target_seconds=$(( ${BACKUP_HOUR#0} * 3600 ))
    delay=$(( target_seconds - now_seconds ))
    [ "$delay" -le 0 ] && delay=$(( delay + 86400 ))

    echo "[scheduler] next backup in ${delay}s (daily at ${BACKUP_HOUR}:00 UTC)"
    sleep "$delay"

    # A failed backup must not stop the scheduler: tomorrow's run might well
    # succeed, and a container that exited three weeks ago is how a stack ends
    # up with no backups and no one noticing.
    /ops/backup.sh || echo "[scheduler] backup failed; staying up for the next run" >&2
done
