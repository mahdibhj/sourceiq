#!/bin/bash
# Starts SQL Server, restores AdventureWorks2022 the first time, and (on every
# start) makes sure the read-only login SourceIQ uses exists with the password
# currently in .env. See docs/DEMO.md.
#
# Idempotent by construction: the restore runs only when the database is
# absent from the data volume, and the login/user/grant statements are all
# "create if missing, otherwise align".
set -euo pipefail

DB_NAME="AdventureWorks2022"
READER_LOGIN="sourceiq_reader"
BACKUP_FILE="/opt/adventureworks/AdventureWorks2022.bak"
SQLCMD="/opt/mssql-tools18/bin/sqlcmd"

fail() {
    echo "adventureworks: $*" >&2
    exit 1
}

# Accepting the SQL Server licence is the operator's decision, never a
# default of this repository: the image refuses to start without it.
if [ "${ACCEPT_EULA:-}" != "Y" ]; then
    fail "SQL Server's licence has not been accepted. Read https://go.microsoft.com/fwlink/?linkid=857698 and, if you accept it, set DEMO_MSSQL_ACCEPT_EULA=Y in .env."
fi
[ -n "${MSSQL_SA_PASSWORD:-}" ] || fail "DEMO_MSSQL_SA_PASSWORD is empty in .env."
[ -n "${DEMO_MSSQL_READER_PASSWORD:-}" ] || fail "DEMO_MSSQL_READER_PASSWORD is empty in .env."

/opt/mssql/bin/permissions_check.sh

/opt/mssql/bin/sqlservr &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null' TERM INT

sqlcmd_sa() {
    # -x: no sqlcmd variable substitution, so a `$(` inside a password stays
    # literal. -b: a T-SQL error is a non-zero exit.
    SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" "$SQLCMD" -C -S 127.0.0.1 -U sa -b -x "$@"
}

echo "adventureworks: waiting for SQL Server"
ready=0
for _ in $(seq 1 90); do
    if ! kill -0 "$pid" 2>/dev/null; then
        fail "SQL Server exited during startup (see the lines above). If the SA password was changed in .env after the first start, it no longer matches the one stored in the volume — see docs/DEMO.md, Reset."
    fi
    if sqlcmd_sa -Q "SET NOCOUNT ON; SELECT 1" >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 2
done
[ "$ready" = 1 ] || fail "SQL Server did not accept the SA login within 3 minutes."

# Accepting the SA login is not the end of startup: on a restart, the
# restored database is still being recovered and any statement that touches
# it fails with "Database 5 cannot be autostarted during server shutdown or
# startup" (Msg 904). sys.databases can be read without starting it.
echo "adventureworks: waiting for ${DB_NAME} to come online"
for _ in $(seq 1 90); do
    state="$(sqlcmd_sa -h -1 -W -Q "SET NOCOUNT ON; SELECT COALESCE((SELECT state_desc FROM sys.databases WHERE name = N'${DB_NAME}'), N'ABSENT')" 2>/dev/null | tr -d '[:space:]' || true)"
    case "$state" in
        ONLINE|ABSENT) break ;;
    esac
    sleep 2
done

# T-SQL string literal: double every single quote.
reader_password_sql="${DEMO_MSSQL_READER_PASSWORD//\'/\'\'}"

setup_sql="$(mktemp)"
trap 'rm -f "$setup_sql"; kill -TERM "$pid" 2>/dev/null' TERM INT
cat >"$setup_sql" <<SQL
SET NOCOUNT ON;
IF DB_ID(N'${DB_NAME}') IS NULL
BEGIN
    PRINT 'adventureworks: restoring ${DB_NAME} (first start only)';
    RESTORE DATABASE [${DB_NAME}] FROM DISK = N'${BACKUP_FILE}'
    WITH MOVE N'AdventureWorks2022' TO N'/var/opt/mssql/data/AdventureWorks2022.mdf',
         MOVE N'AdventureWorks2022_log' TO N'/var/opt/mssql/data/AdventureWorks2022_log.ldf',
         RECOVERY, STATS = 25;
END
GO
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'${READER_LOGIN}')
    CREATE LOGIN [${READER_LOGIN}] WITH PASSWORD = N'${reader_password_sql}', DEFAULT_DATABASE = [${DB_NAME}], CHECK_POLICY = ON;
ELSE
    ALTER LOGIN [${READER_LOGIN}] WITH PASSWORD = N'${reader_password_sql}';
GO
USE [${DB_NAME}];
IF USER_ID(N'${READER_LOGIN}') IS NULL
    CREATE USER [${READER_LOGIN}] FOR LOGIN [${READER_LOGIN}];
-- Read every table and view, read object definitions (views, procedures and
-- functions, for the routines scan). Nothing else: no EXECUTE, no write.
ALTER ROLE db_datareader ADD MEMBER [${READER_LOGIN}];
GRANT VIEW DEFINITION TO [${READER_LOGIN}];
GO
SQL

# The setup is idempotent: if SQL Server is still finishing its startup
# (Msg 904 above), try again for up to a minute before giving up.
setup_ok=0
for attempt in $(seq 1 12); do
    if sqlcmd_sa -i "$setup_sql"; then
        setup_ok=1
        break
    fi
    echo "adventureworks: setup attempt ${attempt} failed, retrying in 5 s"
    sleep 5
done
if [ "$setup_ok" != 1 ]; then
    rm -f "$setup_sql"
    kill -TERM "$pid" 2>/dev/null || true
    fail "setup failed (see the SQL Server message above)."
fi
rm -f "$setup_sql"
echo "adventureworks: ready — ${DB_NAME}, read-only login ${READER_LOGIN}"

# A TERM interrupts the first `wait`; the second lets SQL Server finish its
# clean shutdown before the container exits.
set +e
wait "$pid"
status=$?
if kill -0 "$pid" 2>/dev/null; then
    wait "$pid"
    status=$?
fi
exit "$status"
