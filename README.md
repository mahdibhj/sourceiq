# SourceIQ

**Understand your data before building anything.**

SourceIQ is an open-source, platform-agnostic data-source intelligence tool. Point it at the databases and APIs
you already have and it helps you learn what is in them — structure, content, quality, relationships, business
rules and usage — then turns that knowledge into documentation you can hand over. It does not target, generate
for or deploy to any platform: understanding the source is the deliverable.

License: [MIT](LICENSE)

![Knowledge graph of the AdventureWorks demo: 71 tables, their 91 declared relations and the queries that read them](docs/images/graph.png)

<table>
  <tr>
    <td><img src="docs/images/profiling.png" alt="Data Profiling: coverage and per-table statistics"></td>
    <td><img src="docs/images/quality.png" alt="Quality &amp; Integrity: findings computed from profiling"></td>
    <td><img src="docs/images/lineage.png" alt="Data Lineage: queries, views and procedures with the tables they read and write"></td>
  </tr>
  <tr>
    <td align="center"><sub>Profiling</sub></td>
    <td align="center"><sub>Quality &amp; integrity</sub></td>
    <td align="center"><sub>Lineage of queries, views and procedures</sub></td>
  </tr>
</table>

<sub>Screenshots: the bundled <a href="#try-the-demo">AdventureWorks demo</a> (Microsoft's sample database on SQL Server).</sub>

## The journey

```
Connect ──► Discover ──► Profile ──► Analyze ──► Explore ──► Document
```

| Step | Screens | What you get |
|---|---|---|
| **Connect** | Data Sources | PostgreSQL, SQL Server, REST and OData sources, with encrypted, write-only credentials and a connection test |
| **Discover** | Discovery, Schema Explorer | What each source exposes compared with what is already catalogued; introspected schemas, tables, columns, keys and declared relations; API endpoint discovery from OpenAPI or OData `$metadata` |
| **Profile** | Data Profiling | Project-wide profiling coverage; row counts, null and distinct counts, min/max and value domains per column |
| **Analyze** | Quality & Integrity, Relationships | Profiling-based findings, **configurable quality rules** (not null, unique, ranges, patterns, accepted values, custom SQL) and **referential-integrity (orphan) checks** run against the source; declared, imported and AI-interpreted relationships, validated by a human |
| **Explore** | Data Lineage, Knowledge Graph, SQL Intelligence, Business Rules & KPIs | Query → table and **column-level lineage** (parsed with sqlglot), static analysis of **views, procedures and functions** (reads, writes, dynamic SQL flagged); a graph of sources, tables, relations, KPIs and queries; conversational read-only SQL in the source's own dialect; business rules and KPIs extracted from your documents and traced to the columns that compute them |
| **Document** | Documentation | Versioned documents built from templates and themes, exported to HTML, PDF and Word |

**AI Insights** — *Agents Studio* lets you design analysis agents visually (prompts, catalog data, SQL
execution, HTTP tools, loops, sub-agents) that run on a LangGraph engine; *Agents Workspace* is where you chat
with them and follow each run step by step. Agents can also run autonomously against a versioned charter with
hard budgets and human escalation. Client documentation (Word, PDF, Excel, web pages) is turned into cited
insights — business rules, glossary, grain — attached to the tables they describe.

AI features work with **Claude (Anthropic), ChatGPT (OpenAI) or Azure OpenAI**, using an API key you configure
per project. Every AI suggestion stays a proposal until someone validates it, and every LLM call is logged with
its token usage and cost.

## Guarantees

- **Read-only.** SourceIQ never writes to a source. Every query goes through a single validation path that only
  accepts one `SELECT`/`WITH` statement, caps results (1000 rows for previews) and applies a timeout. Use a
  read-only database account as well.
- **Bounded impact.** Profiling, quality rules and integrity checks are triggered explicitly by a user and are
  time-limited. Profiling-based quality findings are computed from stored profiling results; configurable
  quality rules and orphan checks **do** query the source — read-only, as counting queries, and time-bounded.
  Views and procedures are read from the system catalog, never executed.
- **Credentials stay protected.** Database passwords, API secrets and LLM keys are encrypted at rest and never
  returned by the API.
- **You decide what reaches an LLM.** Metadata (names, types, statistics) is what the agents work from; per
  datasource you decide whether sampled real values may ever be sent to a model.
- **Access control everywhere.** Multi-tenant organizations and projects, with a module × verb permission
  model enforced on every API view (deny by default) and an audit log of sensitive actions.

The full security model, its known limitations and what data leaves the platform are described in
[`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md) and [`docs/DATA_FLOW.md`](docs/DATA_FLOW.md).

## Quick start (Docker Compose)

Requirements: Docker with Docker Compose v2.

```bash
git clone <repository URL> sourceiq && cd sourceiq
cp .env.example .env
# Fill in every "change-me" value: POSTGRES_PASSWORD (and the same password in DATABASE_URL),
# REDIS_PASSWORD (and in the four redis:// URLs), API_SECRET_KEY, FERNET_KEY, BACKUP_PASSPHRASE.
# .env.example shows a one-line command to generate each one. The backend refuses to start with example secrets.
docker compose up -d --build --wait   # returns once the backend has migrated its database
docker compose exec backend python manage.py createsuperuser   # optional: a platform super user
```

Then open **http://localhost:8180** (Traefik serves the app and its real-time WebSocket on one origin). The
Next.js app is also reachable directly on http://localhost:3100, without real-time updates. Ports are set by
`PROXY_PORT` and `FRONTEND_PORT` in `.env`.

Sign up, create an organization and a project, add an LLM provider key in the project's AI settings, then
connect your first data source.

## Try the demo

A demo profile starts Microsoft's **AdventureWorks 2022** sample (SQL Server 2022 Developer edition: 71 tables,
91 foreign keys, views, procedures and functions) next to the stack, and a management command creates a demo
user, organization and project already connected, introspected, profiled and checked. No LLM key is needed.

In `.env`, set:

- `DEMO_MSSQL_ACCEPT_EULA=Y` — this means you accept Microsoft's SQL Server licence terms;
- `DEMO_MSSQL_SA_PASSWORD` and `DEMO_MSSQL_READER_PASSWORD`;
- `DATASOURCES_ALLOWED_PRIVATE_HOSTS=adventureworks` — SourceIQ refuses private hosts unless they are
  explicitly allowed, and the demo database lives on the compose network.

```bash
# --wait returns once every service is healthy: the backend has migrated its
# database and the demo database is restored (a few minutes on the first start)
docker compose --profile demo up -d --build --wait
docker compose exec backend python manage.py seed_demo
```

Log in as `demo` with the printed password and open **AdventureWorks demo**. Needs an x86_64 host, about 2 GB
of extra RAM and internet access on the first build. Details, a suggested walkthrough and how to reset it are
in [`docs/DEMO.md`](docs/DEMO.md).

## Configuration

All configuration is in `.env` (documented line by line in [`.env.example`](.env.example)):

| Setting | Purpose |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.development` locally, `config.settings.production` for any deployment (requires `ALLOWED_HOSTS` and an explicit `FRONTEND_URL`) |
| `API_SECRET_KEY`, `FERNET_KEY` | JWT signing key and the key that encrypts stored secrets — generate them, keep them safe |
| `DATABASE_URL`, `POSTGRES_*` | SourceIQ's own metadata database (PostgreSQL 16) |
| `REDIS_PASSWORD`, `CELERY_*`, `CHANNELS_REDIS_URL`, `CACHE_URL` | Celery broker/results, WebSocket layer, cache and rate-limit counters |
| `DATASOURCES_ALLOWED_PRIVATE_HOSTS` | Hosts a datasource may point at although they resolve to a private address — on-premises databases, the demo's `adventureworks` (empty = none) |
| `COOKIE_SECURE` | `true` behind HTTPS |
| `BACKUP_*` | Encrypted daily backups of the metadata database |

LLM provider keys are not environment variables: they are configured per project in the UI and stored
encrypted. For HTTPS, add the TLS overlay: `docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d`.
Deployment, backups and restore: [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

## Architecture

```
Next.js 15 (App Router, BFF cookie auth, TanStack Query)
        │  /api/v1/…
Django 5 + DRF (ASGI, Channels) ── permission module on every view
        ├── Celery workers (introspection, profiling, quality checks, AI agents)
        └── connectors ── read-only validation ──► your databases and APIs
PostgreSQL (SourceIQ metadata) · Redis (broker, cache, WebSocket layer)
```

The stack runs PostgreSQL, Redis, the Django backend, a Celery worker, a backup scheduler, the Next.js frontend
and a Traefik proxy. Adding a new kind of source means writing one connector class — see
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — domains, apps, data model, connector interface, guarantees, limitations
- [`docs/backend/`](docs/backend/README.md) — backend conventions and functional inventory
- [`docs/frontend/`](docs/frontend/README.md) — frontend architecture and screens
- [`docs/ROLES_AND_PERMISSIONS.md`](docs/ROLES_AND_PERMISSIONS.md) — the permission model
- Feature references: [data sources & APIs](docs/API_DATASOURCES.md), [catalog & profiling](docs/CATALOG_APP.md),
  [client documentation](docs/DATASOURCE_KNOWLEDGE.md), [KPIs](docs/KPI_PROCESSING.md),
  [SQL Intelligence & lineage](docs/SQL_DEV.md), [documentation module](docs/DOCUMENTATION_MANAGEMENT.md),
  [agents](docs/AGENT_BUILDER.md), [agents engine](docs/AGENTS_ENGINE.md)
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — what is not built yet

## Development and testing

```bash
# Backend (inside the backend image, against the compose database)
docker compose run --rm backend python manage.py test --noinput --parallel 1
docker compose run --rm backend python manage.py makemigrations --check --dry-run

# Frontend
cd frontend && npm ci && npx tsc --noEmit && npm run lint && npm test

# End-to-end (Playwright) on the full stack
docker compose -f docker-compose.yml -f docker-compose.e2e.yml up -d --build
cd frontend && E2E_BASE_URL=http://localhost:8180 npm run test:e2e -- --workers=1
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and conventions. CI runs on every pull request
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Contributing and security

Contributions are welcome — please read [CONTRIBUTING.md](CONTRIBUTING.md) and our
[Code of Conduct](CODE_OF_CONDUCT.md). To report a vulnerability, follow [SECURITY.md](SECURITY.md) (private
GitHub advisory, never a public issue).

## Stack

Django 5, Django REST Framework, Celery, Channels, LangGraph, sqlglot, DuckDB, WeasyPrint · PostgreSQL 16,
Redis 7 · Next.js 15, React 19, TanStack Query, Tailwind CSS, React Flow · Docker Compose, Traefik.

## License

SourceIQ is released under the [MIT License](LICENSE).
