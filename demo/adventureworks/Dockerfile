# SQL Server 2022 with Microsoft's AdventureWorks sample database, for the
# SourceIQ demo (docs/DEMO.md). Started only by `docker compose --profile demo`.
#
# Stage 1 fetches the sample backup and refuses to continue unless its SHA-256
# matches the pinned value: a build that silently restored whatever the URL
# served that day would make the demo unreproducible, and would restore an
# unverified file into a database server.

FROM alpine:3.20 AS fetch

# AdventureWorks (OLTP) 2022, from the `adventureworks` release of
# github.com/microsoft/sql-server-samples (MIT licence). The release asset has
# no published checksum; this one was recorded from that asset on 2026-12-20.
ARG ADVENTUREWORKS_URL=https://github.com/Microsoft/sql-server-samples/releases/download/adventureworks/AdventureWorks2022.bak
ARG ADVENTUREWORKS_SHA256=d17567adb1521f972e1dc183a7216cea869c4580b5d75632425bcadbaf82ce5e

RUN apk add --no-cache curl \
    && curl -fsSL --retry 3 -o /AdventureWorks2022.bak "$ADVENTUREWORKS_URL" \
    && echo "$ADVENTUREWORKS_SHA256  /AdventureWorks2022.bak" | sha256sum -c -


FROM mcr.microsoft.com/mssql/server:2025-latest

COPY --from=fetch --chown=mssql:mssql /AdventureWorks2022.bak /opt/adventureworks/AdventureWorks2022.bak
COPY --chmod=0755 entrypoint.sh /opt/adventureworks/entrypoint.sh

USER mssql
ENTRYPOINT ["/opt/adventureworks/entrypoint.sh"]
