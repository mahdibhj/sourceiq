# Backup runner: postgres:16-alpine for pg_dump/pg_restore of the matching
# server major version, plus the openssl CLI, which the base image does not
# ship (it links the library, but installs no binary).
#
# A built image rather than `apk add` at container start: a backup service that
# needs the network before it can do anything is a backup service that stops
# working the day the package mirror is unreachable — which tends to be the
# same day everything else is going wrong.
FROM postgres:16-alpine

RUN apk add --no-cache openssl

COPY backup.sh restore.sh backup-scheduler.sh /ops/
RUN chmod +x /ops/*.sh

ENTRYPOINT ["/bin/sh", "/ops/backup-scheduler.sh"]
