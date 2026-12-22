# Demo — SourceIQ on AdventureWorks

A one-command demo of SourceIQ against a real SQL Server: Microsoft's
**AdventureWorks 2022** sample database (OLTP), restored into a SQL Server 2022
container that runs alongside the stack, and a ready-made workspace that has
already catalogued it.

AdventureWorks models a fictitious bicycle manufacturer: 6 business schemas
(`HumanResources`, `Person`, `Production`, `Purchasing`, `Sales`, `dbo`), 71
tables with 91 declared foreign keys, 20 views, 10 stored procedures and 11
functions — and the column types real SQL Server schemas have
(`hierarchyid`, `geography`, `xml`, `uniqueidentifier`, `money`,
`nvarchar(max)`, `varbinary(max)`). It exercises every deterministic part of
SourceIQ without an LLM key; add one and the AI features work on it too
(see [§1](#1-what-the-demo-contains)).

---

## 1. What the demo contains

`docker compose --profile demo` adds one service, `adventureworks`
(`sourceiq_adventureworks`):

- SQL Server 2022, **Developer edition** (`mcr.microsoft.com/mssql/server:2022-latest`);
- AdventureWorks2022 restored from Microsoft's published backup
  (`AdventureWorks2022.bak`, release `adventureworks` of
  [microsoft/sql-server-samples](https://github.com/microsoft/sql-server-samples), MIT licence).
  The file is downloaded when the image is built and **its SHA-256 is checked**
  against the value pinned in `demo/adventureworks/Dockerfile`; the build fails
  on any mismatch;
- a dedicated read-only login, `sourceiq_reader`: member of `db_datareader`
  and granted `VIEW DEFINITION` on AdventureWorks2022 — it can read every table
  and view and read object definitions, nothing else (no `EXECUTE`, no write).
  This is the login SourceIQ connects with;
- data in the named volume `sourceiq_adventureworks_data`; no host port is
  published — the backend and the Celery worker reach it as
  `adventureworks:1433` on the compose network.

`python manage.py seed_demo` then builds, through the same services the API
and the Celery tasks use:

| Object | Value |
|---|---|
| User | `demo` (password: `DEMO_USER_PASSWORD`, or generated and printed once) |
| Organization | SourceIQ Demo (`sourceiq-demo`), `demo` is its owner |
| Project | AdventureWorks demo, `demo` is its owner |
| Datasource | AdventureWorks 2022 (SQL Server) — `adventureworks:1433`, database `AdventureWorks2022`, login `sourceiq_reader` |
| Catalogue | every table introspected; the declared foreign keys become relations |
| Profiling | every table profiled (row counts, nulls, distinct values, min/max, samples) |
| Routines | views, procedures and functions scanned; reads/writes/calls of each, and the column lineage of each view |
| Quality rules | 7 example rules, run once, plus an orphan check on every relation (see below) |
| SQL worksheets | two final worksheets (revenue by territory and year, top products), previewed against the source |

The example quality rules:

| Table.column | Rule | Expected |
|---|---|---|
| `Person.EmailAddress.EmailAddress` | not null | passes |
| `Person.EmailAddress.EmailAddress` | like `%_@_%._%` | passes |
| `Sales.SalesOrderDetail.OrderQty` | range 1–100 | passes |
| `Sales.SalesOrderHeader.Status` | accepted values 1–6 | passes |
| `Production.Product.ProductNumber` | unique | passes |
| `Person.Person.MiddleName` | not null (severity info) | **fails** — on purpose, so the screens show a failure |
| `Sales.SalesOrderHeader` | at least 1,000 rows | passes |

What `seed_demo` does **not** do: call an LLM. The AI features — Schema
Narrator (table and column descriptions), Relationship Interpreter, the SQL
chat — need a key: open the project's **Settings → AI**, add a Claude or OpenAI
key (Claude defaults to `claude-opus-5-6`, OpenAI to `gpt-4o`), and they work on
the demo datasource like on any other. Good first steps for a live demo:

- **Schema Explorer → `Sales.SalesOrderHeader` → "Describe table again"**: the
  description, grain and business entity come back in 15–30 s, as a suggestion
  to accept.
- **SQL Intelligence → "+ New"**, prompt *"Top 5 products by revenue in 2013,
  with their category and units sold"*: the chat drafts the SQL for SQL Server,
  explains it, and lists the source tables it reads; **Preview** runs it
  read-only against AdventureWorks.

---

## 2. Prerequisites

- Docker with Compose v2, and the normal SourceIQ stack configured
  (`.env` from `.env.example`, see [`README.md`](../README.md)).
- An **x86_64** (amd64) Docker host. Microsoft publishes no ARM image of SQL
  Server; on Apple silicon it runs only under emulation, slowly if at all.
- About **2 GB of RAM** for SQL Server on top of the stack
  (`DEMO_MSSQL_MEMORY_LIMIT_MB`, 2048 by default; SQL Server refuses to start
  under 2 GB of memory available to the container).
- About 2.5 GB of disk: the image (~1.9 GB, the 210 MB backup included) and the
  restored database (~300 MB).
- Internet access the first time, to pull the SQL Server image and download the backup.
- **Accepting Microsoft's SQL Server licence terms.** The Developer edition is
  free for development, test and demonstration, not for production use. Read
  the [licence terms](https://go.microsoft.com/fwlink/?linkid=857698); setting
  `DEMO_MSSQL_ACCEPT_EULA=Y` in `.env` means you accept them. This repository
  never sets it for you, and the demo database refuses to start without it.

---

## 3. Running it

### 3.1 Settings (`.env`)

```dotenv
# Y = you accept Microsoft's SQL Server licence terms (see §2).
DEMO_MSSQL_ACCEPT_EULA=Y
# SQL Server's password policy applies: 8+ characters, three of
# upper case / lower case / digits / symbols. Generate both:
#   python -c "import secrets; print(secrets.token_urlsafe(24) + 'aA1!')"
DEMO_MSSQL_SA_PASSWORD=...
DEMO_MSSQL_READER_PASSWORD=...
# Optional: the demo user's password (generated and printed once if empty).
DEMO_USER_PASSWORD=

# Declares the demo database as a private host SourceIQ may connect to (see below).
DATASOURCES_ALLOWED_PRIVATE_HOSTS=adventureworks
```

All of them are in `.env.example`. The `DEMO_*` ones are ignored by the normal stack.

**Why `DATASOURCES_ALLOWED_PRIVATE_HOSTS`.** SourceIQ refuses to save (or test
from the creation form) a datasource whose host resolves to a private address
unless that host is declared — otherwise a datasource could point at the platform's own
PostgreSQL or Redis, or at a cloud metadata endpoint, and turn every
connection test or preview into a probe of the internal network
(`SECURITY_REVIEW.md` S-04). The demo database lives on the compose
network, so it is such a host: it is declared like any on-premises database,
one host at a time, rather than by relaxing the check. `seed_demo` applies the
same check and stops with this explanation if the declaration is missing. If
the variable already lists hosts, add `adventureworks` to the comma-separated
list.

The same applies to **any datasource created through the UI or the API**, not
only the seeded one: the host check runs on the connection test and every time
a datasource's host or port is saved. A database of your own on the compose
network, the Docker host, a LAN or a VPN has to be listed in
`DATASOURCES_ALLOWED_PRIVATE_HOSTS` too (exact host names, comma-separated),
and the backend restarted (`docker compose up -d backend celery`).

### 3.2 Start

```bash
# --wait returns once every service is healthy: the backend has applied its
# migrations (a few minutes on a fresh database) and the demo database is
# restored. Without it, seed_demo can start before the migrations are done.
docker compose --profile demo up -d --build --wait
docker compose exec backend python manage.py seed_demo
```

Then open the app (`http://localhost:8180`, or `${PROXY_PORT}`), log in as
`demo` with the password printed by `seed_demo` (or `DEMO_USER_PASSWORD`) and
open the **AdventureWorks demo** project.

Measured on a 16-core x86_64 Docker host with 8 GB:

| Step | Time |
|---|---|
| Demo image build (first time: 210 MB download + checksum, SQL Server image already pulled) | ~70 s, network-bound |
| First start to healthy (restore + login) | ~1.5 min |
| Later starts to healthy | ~20 s |
| `seed_demo`, first run on a fresh database (SQL Server still cold) | ~1 min 50 s |
| `seed_demo`, re-run | ~1 min |

`seed_demo` runs every step synchronously in the command (not through Celery),
so it prints a timing and a result per step and needs no worker. It is
idempotent: a re-run refreshes the catalogue, the profiles, the routines and
the checks, and creates no duplicate. It refuses to run when
`ENVIRONMENT=production` unless given `--force` — a demo user with a printed
password has no place in production.

### 3.3 Adding the datasource by hand instead

The demo database is an ordinary SQL Server: once its host is declared (§3.1)
you can add it from the UI too — **Datasources → Add**, type MSSQL, host
`adventureworks`, port 1433, database `AdventureWorks2022`, user
`sourceiq_reader`, password `DEMO_MSSQL_READER_PASSWORD` — and walk through
the introspection picker yourself.

**Connecting a real source afterwards.** Do as the demo does: give SourceIQ a
login that can only read (`db_datareader` + `VIEW DEFINITION` on SQL Server,
`SELECT` grants on PostgreSQL), never an owner or admin account. SourceIQ
refuses anything but a single `SELECT` and runs every query in a read-only
session (PostgreSQL) or a rolled-back transaction (SQL Server), but a read-only
login is the only real guarantee ([`SQL_DEV.md`](./SQL_DEV.md) §4,
[`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) §3.6).

---

## 4. Reset and removal

```bash
# Re-seed from scratch (keeps the SQL Server data): delete the project in the
# UI, or the organization in the Django admin, then
docker compose exec backend python manage.py seed_demo

# Reset the demo database (a fresh restore on next start)
docker compose --profile demo rm -sf adventureworks
docker volume rm sourceiq_adventureworks_data
docker compose --profile demo up -d adventureworks

# Remove the demo completely
docker compose --profile demo rm -sf adventureworks
docker volume rm sourceiq_adventureworks_data
docker image rm sourceiq-adventureworks
```

The SA password is written into the volume at the first start: changing
`DEMO_MSSQL_SA_PASSWORD` afterwards requires the reset above. The reader's
password, on the other hand, is re-applied at every start — change
`DEMO_MSSQL_READER_PASSWORD`, restart the service, re-run `seed_demo` (it
updates the datasource).

---

## 5. Troubleshooting

| Symptom | Cause, fix |
|---|---|
| `adventureworks: SQL Server's licence has not been accepted` in the logs | `DEMO_MSSQL_ACCEPT_EULA` is not `Y` (§2, §3.1). |
| `DEMO_MSSQL_SA_PASSWORD is empty` / `… READER_PASSWORD is empty` | Add them to `.env` (§3.1). |
| Container exits at once; logs mention the password policy | A password too simple for SQL Server: 8+ characters, three character classes. |
| `SQL Server exited during startup` after an SA password change | The volume holds the first SA password — reset (§4). |
| The service stays `starting`, then `unhealthy` | `docker compose --profile demo logs adventureworks`. Usually memory: SQL Server needs 2 GB available to the container (Docker Desktop: Settings → Resources). |
| `seed_demo`: `Cannot connect to adventureworks:1433` | The service isn't up or healthy yet, or `DEMO_MSSQL_READER_PASSWORD` changed in `.env` and the service wasn't restarted. |
| Build fails at `sha256sum -c` | The downloaded backup is not the pinned one (network proxy, truncated download, or Microsoft replaced the asset). Retry; if the asset really changed, verify the new file and update `ADVENTUREWORKS_SHA256`. |
| `exec format error` / very slow start on Apple silicon | No ARM image of SQL Server exists (§2). |
| `seed_demo` or the UI says the host "resolves to a private or reserved address" | `DATASOURCES_ALLOWED_PRIVATE_HOSTS` doesn't list `adventureworks`, or the backend wasn't restarted since (§3.1). |
| `seed_demo`: `Could not resolve adventureworks` | The demo service isn't running: `docker compose --profile demo up -d`. |
| Port 1433 needed from the host (SSMS, Azure Data Studio) | Uncomment the `ports:` lines of the `adventureworks` service (it publishes 14330 by default, as 1433 is often taken by a local SQL Server). |

---

## 6. What was verified on it

The run that wrote this page (2026-12-20) exercised, against this exact
database: introspection of the 71 tables (91 relations from declared foreign
keys), profiling of all 71 (including `hierarchyid`, `geography`, `xml`,
`uniqueidentifier`, `money`, `time`, `nvarchar(max)` and `varbinary(max)`
columns), the seven rules above including `like`, the 91 orphan checks, the
routines scan (20 views, 10 procedures, 11 functions) with the static
analysis of the procedures, column lineage of the views (for instance
`HumanResources.vEmployee`, `Sales.vSalesPerson`), and SQL previews written
with `TOP`. Five defects it surfaced were fixed, each with a regression test:
SQL Server CLR types reflected as an unknown type (shown as `NULL`, and
failing `Person.Address`'s profiling), collation noise in every string type
(`NVARCHAR(50) COLLATE "…"`), whole photos and documents stored as hex in
profiling samples, `uniqueidentifier` values breaking JSON storage of query
results, and recursive CTEs declared with a column list reported as tables
read by a procedure.
