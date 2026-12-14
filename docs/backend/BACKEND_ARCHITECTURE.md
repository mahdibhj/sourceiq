# SourceIQ — Backend Architecture

> Complements [`ARCHITECTURE.md`](../ARCHITECTURE.md) (data model and functional breakdown) with the technical
> conventions of the Django project.

---

## 1. Tech stack

| Component | Choice |
|---|---|
| Language / framework | Python 3.11, Django 5.x |
| API | Django REST Framework (API-only, no server-side rendering) |
| API schema | `drf-spectacular` (OpenAPI 3), served at `/api/schema/` with Swagger UI at `/api/docs/` |
| Authentication | `djangorestframework-simplejwt` (JWT access/refresh) |
| Asynchronous tasks | Celery + Redis (broker & result backend) |
| Database | PostgreSQL 16 |
| File storage | Local `FileField`, shared between `backend` and `celery` through a Docker volume (`./volumes/media`) |
| Secret encryption | Custom Fernet field (`config/encryption.py`, `EncryptedTextField`) |
| Tests | `django.test.TestCase` (unittest, built into Django) |
| Application server | Gunicorn + Uvicorn worker (ASGI, `config/asgi.py`): HTTP and WebSocket (Channels) in a single server |
| Agent engine | LangGraph + Postgres checkpointer (`langgraph-checkpoint-postgres`) |
| Sources | SQLAlchemy (psycopg2, pymssql); REST/OData APIs via `requests` + in-memory DuckDB; SQL parsing with sqlglot |
| Containers | Docker / docker-compose (compose project `sourceiq`) |

---

## 2. Project layout

```
backend/
├── manage.py
├── requirements.txt
├── requirements-dev.txt
├── config/                       # Django settings
│   ├── asgi.py                   # HTTP + WebSocket (ProtocolTypeRouter)
│   ├── celery.py                 # Celery app, per-app task autodiscovery
│   ├── encryption.py             # EncryptedTextField (Fernet)
│   ├── exceptions.py             # JSON error handler
│   ├── network.py                # outbound network guard
│   ├── test_runner.py
│   ├── urls.py                   # /api/v1/... + /api/schema/ + /api/docs/
│   ├── wsgi.py
│   └── settings/ (base.py, development.py, production.py, validation.py)
└── apps/
    ├── accounts/  audit/  authz/  organizations/
    ├── projects/                # dashboard, lineage, graph, demo_seed.py + `seed_demo` command
    ├── datasources/             # connectors (connectors/), REST/OData APIs (api/)
    ├── catalog/                 # introspection, profiling (mssql_types.py: SQL Server CLR types), quality, quality checks, narration, relations
    ├── knowledge/               # client documentation → insights
    ├── llm/  kpis/  sqldev/
    ├── agents_studio/  agents_workspace/  agents_runtime/  agents_realtime/
    ├── documentation/           # collectors/, renderers/, seeds.py
    └── origin_systems/
```

Each app follows the standard DRF layout:

```
apps/<app>/
├── models.py          # (or models/ if a model needs its own file)
├── serializers.py
├── views.py           # DRF ViewSets / APIViews
├── permissions.py     # app-specific permissions, if needed
├── urls.py            # DRF routes, included in config/urls.py under /api/v1/
├── tasks.py           # the app's Celery tasks (introspection, profiling, LLM calls, exports, agent runs…)
├── admin.py
├── apps.py
├── migrations/
└── tests.py           # or dedicated test_*.py files when the volume justifies it
```

Apps are declared as `apps.accounts`, `apps.catalog`, etc. in `INSTALLED_APPS`, keeping `config/` and `apps/`
cleanly separated.

---

## 3. Configuration & environment variables

- Variables are read with `django-environ`, from the same root `.env` file used by `docker-compose.yml`.
- `config/settings/base.py` holds everything shared; `development.py` is the local-machine profile (`DEBUG`,
  `ALLOWED_HOSTS = ["*"]`, open CORS) and `production.py` the deployment profile. Selected with
  `DJANGO_SETTINGS_MODULE=config.settings.development|production`.
- **Two secrets are validated at import time** (`config/settings/validation.py`): `API_SECRET_KEY`, which signs
  every JWT, and `FERNET_KEY`, which encrypts every client secret. A sample value, a `django-insecure-` prefix, a
  key that is too short or an invalid Fernet key raise `ImproperlyConfigured` and **prevent startup** — otherwise
  both failures would be silent (the app would start, serve traffic and look healthy). No error message contains
  the value.
- **`production.py` also refuses to start** without `ALLOWED_HOSTS`, or with `FRONTEND_URL=*` (CORS open to any
  origin with credentials). It sets `SECURE_PROXY_SSL_HEADER` (TLS terminates at Traefik, not at Django — without
  it `SECURE_SSL_REDIRECT` loops), one-year HSTS, `X_FRAME_OPTIONS=DENY`, `SECURE_CONTENT_TYPE_NOSNIFF` and
  `SECURE_REFERRER_POLICY`. `SECURE_SSL_REDIRECT` can be switched by an environment variable, for the sole case
  of a deployment whose TLS is not terminated yet.
- **Cache**: Redis, index 3 (`CACHE_URL`). It is not an optimisation cache — it stores the DRF throttling
  counters (§4); a per-process `LocMemCache` would divide every limit by the number of Gunicorn workers.
- **Redis index usage**: 0 Celery broker, 1 result backend, 2 channel layer (WebSocket), 3 cache/throttling.
  Redis requires a password (`--requirepass`), so every URL carries it.
- **Per-service variables** (`docker-compose.yml`): only `backend` and `celery` receive the full `.env` — they
  are the two Django processes. `postgres`, `redis` and `frontend` receive only what they use, named explicitly;
  the Next.js server therefore never sees `FERNET_KEY` or `API_SECRET_KEY` (it holds no secret, see the BFF
  pattern).
- The compose file has no weak defaults for sensitive values (no default database password, no password-less
  Redis URL): they are declared as `${VAR:?}`, so a missing `.env` fails loudly instead of silently running with
  a default.

---

## 4. API conventions

- **Versioning**: everything under `/api/v1/`, one set of routes per app mounted in `config/urls.py`.
- **ViewSets**: `ModelViewSet` by default; `GenericViewSet` + mixins when full CRUD makes no sense (e.g.
  `QueryExec` does not allow an arbitrary `PUT` after execution).
- **Pagination**: `PageNumberPagination` by default (page size configurable per view if needed).
- **Module-based authorization** (`apps.authz`, specification: [`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md))
  is **the single pattern** for permissions:
  - `RoleProfile` + `ModulePermission` hold the **module × verb** matrix; the five verbs are `view` / `edit` /
    `run` / `approve` / `manage`, with `run` and `approve` deliberately **orthogonal** to `edit` (an AI
    generation is not a rename, a validation is not a write).
  - `apps.authz.resolver.effective_project_grid(user, project)` returns `{module: frozenset(actions)}`, or
    **`None`** if the caller is not a member of the organization. `None` ≠ empty grid: the former is a 404, the
    latter means "member, but this project is not open to you". Cost bounded to **4 queries**, regardless of
    how many roles the user holds. Memoised on the request object and **never in Redis** — a revocation must
    take effect immediately.
  - `HasModulePermission(module)` / `HasOrganizationModulePermission(module)`: the verb is derived from the HTTP
    method (`SAFE_METHODS → view`, otherwise `edit`) and overridden on run, approval and secret endpoints. **Four
    ways to override it, from most to least specific**:
    1. `required_action_map = {"<viewset action>": Action.X}` — for a `ViewSet`, whose operations have names
       (`create`, `reanalyze`, `run`);
    2. `required_action_by_method = {"POST": Action.X}` — for an `APIView`, which only has methods (useful when
       POST and DELETE on the same view mean different things);
    3. `required_write_action = Action.X` — raises the bar **for writes only**, reads staying at `view`. **The
       form to use for anything touching a secret**: a scalar `required_action = MANAGE` also applies to `GET`
       and silently forbids reading to those who had it;
    4. `required_action = Action.X` — for a single-method view.
  - A view that does not declare its `module` raises `ImproperlyConfigured` — *deny by default* at routing level.
    The test `apps.authz.tests.EveryViewDeclaresItsModuleTests` walks the URLconf and fails if a view is routed
    without an authorization decision; its exemption list gives a reason per entry, and two assertions keep it
    from going stale.
  - Response codes: non-member → **404**; member without `view` on the module → **404** (the project's structure
    is not disclosed); `view` but not the attempted verb → explicit **403**, plus an `authz.denied` event in
    `apps.audit`.
  - **Seeded built-in roles**: `apps/authz/migrations/0003_seed_builtin_role_profiles.py` and
    `0004_seed_new_role_profiles.py` (reference grids in `apps/authz/recommended.py`).
  - Two project-level gates sit next to the module classes in `apps.projects.permissions`:
    `ProjectAccessPermission` (reading a project's own row needs *some* access to the project; writing it needs
    `project_settings: edit`) and `IsProjectMember` (any member, any role including `viewer`, may read and write
    — the only gate deliberately outside the module model, reserved for personal preferences such as
    `ProjectUiOrder`, where the row written is always scoped to `request.user` in the view).
  - `OrganizationScopedQuerySetMixin` (`apps.organizations.mixins`) filters querysets by the current
    organization to prevent cross-tenant leaks. Queryset scoping and authorization remain two distinct concerns.
- **Audit log** (`apps.audit`): an append-only `AuditEvent` table and a single write entry point,
  `apps.audit.services.record()`, which **never raises** — a failed audit write must not turn a successful role
  change into a 500; the failure goes to the server log. `metadata` never contains a secret value. Other
  features write their own event names without touching the model.
- **Generic drag-reorder** (`apps.projects`): `ProjectUiOrder` (`user`, `project`, opaque `scope`, JSON `order` —
  [`ARCHITECTURE.md`](../ARCHITECTURE.md) §6) + `ProjectUiOrderView` (`GET`/`PUT
  /api/v1/projects/{id}/ui-order/{scope}/`, `IsProjectMember`) is the generic per-(user, project) store for any
  drag-reorder UI. The backend never knows what `scope` or the stored ids mean — merging with the current real
  ids (staleness) is handled by the frontend (`mergeOrder`, see
  [`frontend/FRONTEND_ARCHITECTURE.md`](../frontend/FRONTEND_ARCHITECTURE.md)). Used by the KPI screen
  ([`KPI_PROCESSING.md`](../KPI_PROCESSING.md) §14); any other screen can reuse it with its own `scope`, without a
  new migration.
- **Throttling**: `AnonRateThrottle`/`UserRateThrottle` as global classes (60/min anonymous, 2000/h
  authenticated), plus three named scopes applied per view — `login` (5/min), `register` (10/h) and
  `connection_test` (10/min). The named scopes are the ones that matter: they bound password brute-forcing,
  mass account creation, and the only endpoint that opens an outbound connection to a caller-chosen host. Rates
  live in `DEFAULT_THROTTLE_RATES` (overridable through `API_THROTTLE_*` variables), classes in
  `apps/accounts/throttling.py`. **The test suite runs with a dummy cache** (`config/test_runner.py`): otherwise
  the sixth `/auth/login/` *of the run* — not of a minute of real traffic — would return 429 and fail an
  unrelated assertion. The limits are only exercised by the tests that install a real local cache.
- **Outbound network guard**: `config/network.py` holds the single definition of "an address the application
  refuses to reach" (private, loopback, link-local — including the cloud metadata endpoint —, reserved,
  multicast). The four paths where a user chooses the host import it: URL ingestion (`knowledge/fetching.py`),
  the agents' HTTP Tool (`agents_runtime/http_tool.py`), SQL datasources (`datasources/net_guard.py`) and
  API datasources (`datasources/api/http.py`). `net_guard.validate_target_host` runs on the ad hoc connection
  test **and** whenever a saved SQL datasource's host or port is set or changed (`DataSourceSerializer`), so a
  stored datasource can't point at the platform's own PostgreSQL, Redis or the metadata address and turn every
  later test, preview or profiling run into a probe of the internal network. The last one goes further: it **pins the validated address** (the
  connection goes to the verified IP, TLS still checking the certificate against the real host name), which
  closes the DNS-rebinding window a "validate then connect" check leaves open — see
  [`API_DATASOURCES.md`](../API_DATASOURCES.md). DNS resolution stays with each caller.
  `DATASOURCES_ALLOWED_PRIVATE_HOSTS` names the hosts allowed to resolve to a private address — empty by
  default; this is where an on-premise client database is declared, one host at a time. LLM provider settings
  have their own allowlist: an Azure OpenAI `azure_endpoint` (where the worker sends prompts and the stored API
  key) must be `https://` on a host ending in one of `LLM_AZURE_ENDPOINT_SUFFIXES` (`*.openai.azure.com`,
  `*.cognitiveservices.azure.com`, `*.services.ai.azure.com` by default; `llm/serializers.py`).
- **Datasource connectors**: `apps/datasources/connectors/` is a package — `base.Connector` (the interface),
  `sql.py` (`SqlConnector`, `PostgresConnector`, `MssqlConnector`), `api.py` (REST / OData, queries executed in
  an in-memory DuckDB), `readonly.py` (read-only guard, caps and `_json_safe`). `get_connector(datasource)`
  picks the class from `db_type.code`; no other module tests `db_type.code` to choose a behaviour. The entry
  points (`connectors.run_read_only_query`, `test_connection`, `build_select_top_n`,
  `catalog.introspection.get_schema_preview` / `introspect_datasource`, `catalog.profiling.profile_table`)
  delegate to the connector; the shared SQLAlchemy implementation lives in `catalog` (`sql_schema_preview`,
  `introspect_sql_datasource`, `profile_sql_table`). The guard (`validate_read_only_select` then `_json_safe`)
  is applied by `Connector.run_read_only_query` around `_execute_read_only`: a new connector cannot forget it.
  Quality rules and referential-integrity checks (`catalog/quality_checks.py`) and routine scans
  (`Connector.list_routines`) go through the same path. Interface table: [`ARCHITECTURE.md`](../ARCHITECTURE.md)
  §4; API sources: [`API_DATASOURCES.md`](../API_DATASOURCES.md).
- **Data exposure to language models**: `DataSource.llm_data_exposure` — `full` / `no_sample_rows` /
  `metadata_only` — decides, per connection, whether the client's real values may appear in a prompt. There is a
  single enforcement point (`apps/catalog/data_exposure.py`), which filters the **data structures** before they
  reach the prompt, not the prompt text: a template therefore cannot leak by omission. The Schema Narrator is
  the only agent concerned — the other five work only on names, types, keys and counts. In `metadata_only`,
  `catalog/profiling.py` stops *reading* values (two query passes fewer), switching to that level purges what had
  already been stored, and quality checks keep no sample values. The full flow, written for a client security
  review: [`DATA_FLOW.md`](../DATA_FLOW.md).
- **Schema**: `drf-spectacular` exposes `/api/schema/` (OpenAPI YAML/JSON) and `/api/docs/` (Swagger UI).
- **Error handling**: a custom DRF handler (`config/exceptions.py`) gives every app a consistent JSON error
  format (`{"detail": ..., "code": ...}`).

---

## 5. Authentication

- `djangorestframework-simplejwt`: `POST /api/v1/auth/register/`, `POST /api/v1/auth/login/`,
  `POST /api/v1/auth/refresh/`, `POST /api/v1/auth/logout/` (blacklists the refresh token) in `apps/accounts`.
  Access tokens live 15 minutes, refresh tokens 7 days; refresh tokens rotate and are blacklisted after rotation.
- The Next.js frontend calls these endpoints server-side (BFF) and never hands the raw JWT to the browser — see
  [`FRONTEND_ARCHITECTURE.md`](../frontend/FRONTEND_ARCHITECTURE.md).

---

## 6. Asynchronous tasks (Celery)

Broker and result backend: Redis. A single default queue.

| App | Tasks |
|---|---|
| `catalog` | `introspect_datasource` (populates `DsTable`/`DsColumn`/`TableRelation`, deterministic), `profile_table` (profiling, deterministic, human-triggered), `run_quality_checks` (configured rules and orphan checks of a datasource, one read-only `COUNT` per check), `narrate_datasource` / `narrate_table` / `narrate_table_columns` / `narrate_column` (**Schema Narrator** agent), `interpret_relations` (**Relationship Interpreter** agent) |
| `knowledge` | `ingest_document` (deterministic: text extraction by format + sectioning; chains into analysis), `analyze_document` (**Document Analyst** agent — [`DATASOURCE_KNOWLEDGE.md`](../DATASOURCE_KNOWLEDGE.md) §6). Image transcription happens *inside* `ingest_document` through the vision path of `llm/client.py`: it is a **transcription**, interpretation remains the Document Analyst's job |
| `kpis` | `extract_document_text` (deterministic), `extract_kpis` (**KPI Extractor** agent) — the **Lineage Mapper** is a synchronous call, see [`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md) |
| `documentation` | `render_export` (PDF / DOCX / HTML rendering of a `DocSnapshot`, status polled) |
| `agents_workspace` | `run_get_answers_for_message_task` (runs a chat message's workflow through the LangGraph engine) |
| `agents_realtime` | `resume_workflow_task` (resumes a paused run after a human answer) |
| `agents_runtime` | `drive_autonomous_run_task` (reasoning loop of an autonomous agent under a charter) |
| `agents_studio` | `run_agent_test_case_task`, `run_charter_eval_case_task` (regression harness) |
| `llm` | No task: shared service `llm/client.py` (`generate_structured` with schema validation + one retry, `generate_text_stream`) abstracting Claude / ChatGPT / Azure OpenAI; logs every call in `LLMCallLog` |
| `sqldev` | `scan_routines` (reads a source's views, procedures and functions via `Connector.list_routines`, on the read-only path, then statically analyses the definitions — never executed; [`SQL_DEV.md`](../SQL_DEV.md) §18). Chat, relevant-table suggestion and query preview stay **synchronous**: short operations, bounded by a timeout, where the user waits for the answer. Read-only preview, ≤ 1000 rows, against the `DataSource` itself ([`SQL_DEV.md`](../SQL_DEV.md)) |

Each agent in detail: [`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md). Introspection and profiling
mechanics: [`CATALOG_APP.md`](../CATALOG_APP.md). Document extraction, KPI Extractor and Lineage Mapper:
[`KPI_PROCESSING.md`](../KPI_PROCESSING.md). SQL Intelligence: [`SQL_DEV.md`](../SQL_DEV.md). Agent engine:
[`AGENTS_ENGINE.md`](../AGENTS_ENGINE.md).

`docker-compose.yml` runs `redis` and a `celery` worker (same image as `backend`), with
`CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND` taken from `.env`.

---

## 7. Secret encryption

A single mechanism for every secret in the data model: `EncryptedTextField` (`config/encryption.py`, Fernet,
key `FERNET_KEY` validated at startup).

| Field | API exposure |
|---|---|
| `DataSource.password_encrypted` | write-only |
| `ApiConnection.auth_secret_encrypted` | write-only |
| `LLMProviderConfig.api_key_encrypted` | write-only |
| `WorkflowSecret.value_encrypted` | write-only (only the name and `has_value` are returned); resolved server-side when an HTTP Tool runs |

Writing a datasource credential or an LLM key requires the `manage` verb (`datasources`, `project_settings`); no
response, log, documentation snapshot or audit event contains a secret value. There is no built-in key rotation:
changing `FERNET_KEY` makes existing secrets unreadable.

---

## 8. File storage

- Django `FileField` / `ImageField` on local storage (`MEDIA_ROOT`), mounted on the `./volumes/media` volume
  shared by `backend` and `celery` — the worker must read what the web process wrote.
- Used by: `kpis.DocResource.file`, `knowledge.DsDocument.file`, `agents_workspace.AgentChatAttachment.file`,
  `documentation.DocExport.file`, logos (`DocTheme`, `OriginSystem`), `Profile.avatar`.
- Object storage (S3, Azure Blob…) would be a storage configuration change, not a model change.

---

## 9. Tests

- `django.test.TestCase` / `APITestCase` per app (`apps/<app>/tests.py`, plus dedicated `test_*.py` files when
  the volume justifies it).
- Hand-written factories, no `factory_boy`.
- Runner `config.test_runner.TerminatingConnectionsTestRunner`, with a dummy cache so throttling does not fail
  unrelated tests (§4). The suite needs PostgreSQL and Redis: run it through the compose stack
  (`docker compose exec backend python manage.py test`).

---

## 10. Docker & deployment

- `docker-compose.yml` (compose project `sourceiq`): `postgres` (`sourceiq_db`), `redis`, `backend` (ASGI),
  `celery`, `backup`, `frontend` (host port `FRONTEND_PORT`, default 3100), Traefik `proxy` (host port
  `PROXY_PORT`, default 8180 — single origin for pages and `/ws/*`, required for real-time features), and an
  optional `adventureworks` SQL Server demo database (compose profile `demo`, see [`DEMO.md`](../DEMO.md)).
  `docker-compose.tls.yml` adds TLS termination. Operations: [`OPERATIONS.md`](../OPERATIONS.md).
- No deployment target is imposed: the stack is a set of standard containers.

---

## 11. App order

`INSTALLED_APPS` order (dependency graph: [`ARCHITECTURE.md`](../ARCHITECTURE.md) §3.2):
`accounts` → `audit` → `authz` → `organizations` → `projects` → `datasources` → `catalog` → `knowledge` → `llm` →
`kpis` → `sqldev` → `agents_studio` → `agents_workspace` → `agents_runtime` → `agents_realtime` →
`documentation` → `origin_systems`.
