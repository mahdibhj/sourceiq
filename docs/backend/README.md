# Backend

Django project for **SourceIQ**, served via Gunicorn with Uvicorn workers (ASGI: HTTP + WebSocket). API-only (Django REST Framework), JWT auth via `djangorestframework-simplejwt`, OpenAPI schema "SourceIQ API" via `drf-spectacular` (`/api/schema/`, `/api/docs/`). Celery + Redis for long tasks, PostgreSQL 16 for storage, LangGraph for the agent engine.

Apps (`backend/apps/`, see [`ARCHITECTURE.md`](../ARCHITECTURE.md) for the data model and the domain map):
- `accounts` — User/Profile, register/login/refresh/logout, own profile.
- `organizations` — multi-tenant root (`Organization`, `OrganizationMembership`), `OrganizationScopedQuerySetMixin`.
- `authz` / `audit` — module × verb authorization (`HasModulePermission`) and the append-only audit log. Spec: [`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md).
- `projects` — `Project`, `UserProjectRole`, `ProjectUiOrder`; read-only project aggregators: dashboard tiles and breakdowns, Data Lineage (`GET /projects/{id}/lineage/`).
- `datasources` — **Source Connectivity**. `DBType` (seeded: `postgresql`, `mssql`, `rest_api`, `odata`), `DataSource` with encrypted, write-only credentials, API connections/endpoints. One connector per source type behind `get_connector()` (`connectors/sql.py`, `connectors/api.py`), live connection testing, OpenAPI/OData endpoint discovery. Spec: [`API_DATASOURCES.md`](../API_DATASOURCES.md).
- `catalog` — **Metadata Intelligence, Data Profiling, Data Quality & Integrity, Relationship Discovery**. Idempotent introspection, one-aggregate-query-per-table profiling, readiness, Schema Narrator and Relationship Interpreter agents, `quality.py` (findings from stored profiling, never a source query) behind `GET /projects/{id}/quality/`, `quality_checks.py` (configurable quality rules and referential-integrity checks — one bounded, read-only COUNT per check against the source), project-wide relations (`GET /projects/{id}/relations/`). Spec: [`CATALOG_APP.md`](../CATALOG_APP.md).
- `knowledge` — client-provided documentation → typed, verbatim-cited insights fed to the agents. Spec: [`DATASOURCE_KNOWLEDGE.md`](../DATASOURCE_KNOWLEDGE.md).
- `kpis` — business documents → business rules & KPIs, KPI → column lineage. Spec: [`KPI_PROCESSING.md`](../KPI_PROCESSING.md).
- `llm` — provider-agnostic client (Claude, ChatGPT, Azure OpenAI) keyed per project, every call logged in `LLMCallLog`. Spec: [`AZURE_OPENAI.md`](../AZURE_OPENAI.md).
- `sqldev` — **SQL Intelligence**: dialect-native worksheets refined by chat, synchronous read-only preview (single `SELECT`/`WITH`, 1000-row cap, statement timeout, read-only session on PostgreSQL), "Query n" numbering per datasource, table- and column-level lineage (`sql_lineage.py`, `column_lineage.py`, `GET /query-execs/{id}/lineage/`), views/procedures/functions scanned from the source (`routines.py`). Spec: [`SQL_DEV.md`](../SQL_DEV.md).
- `agents_studio` / `agents_workspace` / `agents_runtime` / `agents_realtime` — agent builder, chat, LangGraph engine, WebSocket. Specs: [`AGENT_BUILDER.md`](../AGENT_BUILDER.md), [`AGENTS_ENGINE.md`](../AGENTS_ENGINE.md), [`AUTONOMOUS_AGENT.md`](../AUTONOMOUS_AGENT.md).
- `documentation` — **Documentation & Reporting**: deliverable composer (no LLM), snapshots, HTML/PDF/DOCX export; built-in themes/templates in `apps/documentation/seeds.py`. Spec: [`DOCUMENTATION_MANAGEMENT.md`](../DOCUMENTATION_MANAGEMENT.md).
- `origin_systems` — reusable, platform-level documentation references (e.g. SAP Business One).

Migrations start from a fresh initial set per app (`0001_initial`, plus `000N_initial` where Django split cross-app foreign keys), plus seed migrations: `authz` role profiles (`0003`, `0004`), `datasources` DB types (`0003`), `kpis` domains (`0002`), `documentation` themes/templates (`0002`).

See [`BACKEND_FUNCTIONALITIES.md`](./BACKEND_FUNCTIONALITIES.md) for the functional inventory by domain and [`BACKEND_ARCHITECTURE.md`](./BACKEND_ARCHITECTURE.md) for conventions.

## Local development

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver 0.0.0.0:8000
```

`DJANGO_SETTINGS_MODULE` selects `config.settings.development` or `config.settings.production` (see root [`.env.example`](../../.env.example)).

## Tests

```bash
python manage.py test
```

## Docker

Built and run via the root [`docker-compose.yml`](../../docker-compose.yml) as the `backend` service, which also runs `manage.py migrate` on container start. Environment variables are sourced from the root `.env` file (see [`.env.example`](../../.env.example)).

**`backend` and `celery` are separate images** even though they share the same build context (`./backend`) — Compose tags them independently. Rebuilding one does not rebuild the other; after a code change, run `docker compose build backend celery` (not just `backend`) or the worker will keep running stale code with old/missing tasks.

### System libraries for PDF export (WeasyPrint)

The Documentation Management PDF export (`apps.documentation`) uses **WeasyPrint**,
which needs native libraries (Pango, Cairo, GDK-PixBuf). They're installed in the
backend `Dockerfile` (`libpango-1.0-0`, `libpangocairo-1.0-0`, `libpangoft2-1.0-0`,
`libgdk-pixbuf-2.0-0`, `libcairo2`, `libffi-dev`, `fonts-dejavu-core`), so **PDF
export works out of the box in Docker**. `pydyf` is pinned to `0.10.0` — 0.11
changed the `PDF()` constructor and breaks WeasyPrint 60.2. Running the backend
outside Docker (bare `pip install -r requirements.txt`) needs those system
packages installed manually, especially painful on Windows — prefer Docker for
any work touching PDF rendering. The renderer fails with an explicit message if
the libraries are missing, never silently.
