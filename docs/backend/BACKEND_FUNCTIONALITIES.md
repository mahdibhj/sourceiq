# Backend Functionalities — SourceIQ

> Functional inventory of the SourceIQ backend, organised by **domain** (the journey Connect → Discover → Profile
> → Analyze → Explore → Document). Data model and app map: [`ARCHITECTURE.md`](../ARCHITECTURE.md); technical
> conventions: [`BACKEND_ARCHITECTURE.md`](./BACKEND_ARCHITECTURE.md). Exact API contract: the `drf-spectacular`
> schema ("SourceIQ API", `/api/schema/`, `/api/docs/`). Each item is a capability (endpoint(s) and/or Celery
> task), not a full endpoint list. The Django app implementing it is named in each heading.

## Guarantees (every domain)

- **Read-only towards sources.** No code path writes to a datasource. Human- or AI-written SQL goes through
  `Connector.run_read_only_query`, which applies `validate_read_only_select` (one `SELECT`/`WITH` statement, no
  DDL/DML keyword) before any connector runs it, caps the result at 1000 rows and sets a statement timeout;
  PostgreSQL additionally opens a `readonly` session. Introspection and profiling only issue metadata reads and
  SQLAlchemy-generated aggregate `SELECT`s. API sources are read with `GET` and queried inside a throw-away,
  locked-down in-memory DuckDB. The guard is syntactic, so a read-only database account remains the recommended
  setup ([`SQL_DEV.md`](../SQL_DEV.md) §4).
- **Credential protection.** Every secret (`DataSource.password_encrypted`, `ApiConnection.auth_secret_encrypted`,
  `LLMProviderConfig.api_key_encrypted`, `WorkflowSecret.value_encrypted`) is Fernet-encrypted at rest and
  write-only in the API; writing one needs the `manage` verb. Documentation collectors use explicit field
  allow-lists (a test proves no `*_encrypted` value reaches a snapshot). Every user-chosen outbound host goes
  through the network guard (`config/network.py`).
- **Bounded profiling.** Always triggered by a human; one aggregate query per table plus two narrow passes
  (distinct values for columns with ≤ 20 of them, 10 sample rows); API tables are profiled on a 5 000-record
  sample. Profiling-derived quality findings (`catalog/quality.py`) re-read stored profiling and never query the source; configured quality rules and orphan checks
  do, one read-only COUNT each, through the same guarded path and always on a human's request. `DataSource.llm_data_exposure`
  (`full` / `no_sample_rows` / `metadata_only`) decides whether real values may reach a prompt — at
  `metadata_only`, profiling stops reading values at all ([`DATA_FLOW.md`](../DATA_FLOW.md)).
- **AI proposes, humans decide.** AI drafts land in `ai_description` or `draft` statuses; nothing overwrites a
  human-written value without an explicit action.

---

## Platform — accounts, organizations, projects

**accounts**
- Register / provision a user (`auth.User` + `Profile`); login (`POST /api/v1/auth/login/`), refresh, logout
  (refresh-token blacklist); view / update own profile.

**organizations**
- Create / update an organization (name, plan, active status); list the caller's organizations.
- Invite / add a member, change their organization role (owner / admin / billing / auditor / member), remove
  them — the last owner can't be removed.
- `OrganizationScopedQuerySetMixin` scopes every downstream queryset to the caller's organizations.

**projects**
- Create a project within an organization (name, description), update it, archive /
  reactivate it (`status`: draft / active / archived).
- Assign / update / revoke project roles (`UserProjectRole`: owner / admin / architect / sql_dev / analyst /
  ai_engineer / reviewer / viewer; several roles per person, grids union).
- **Overview dashboard** — `GET /projects/{id}/dashboard/`: one plain `COUNT`/`SUM` per journey step —
  `datasource_count`, `source_table_count`, `profiled_table_count`, `relation_count`, `insight_count`
  (non-rejected knowledge insights), `approved_kpi_count` (validated, non-archived), `final_query_count` (final,
  non-archived worksheets), `total_tokens`. `GET /projects/{id}/dashboard/breakdown/{tile}/` breaks a tile down:
  `datasources` (tables per datasource), `source_tables` (by documentation status), `profiled_tables` (per
  datasource), `relations` (validated vs pending review), `insights` (by kind), `approved_kpis` (by domain),
  `final_queries` (by status), `tokens` (`?dimension=task|provider|user|status`).
- Per-user, per-project drag-reorder store (`GET`/`PUT /projects/{id}/ui-order/{scope}/`, opaque `scope`).

---

## Source Connectivity — `datasources`

- List database types (`DBType`, seeded active: `postgresql`, `mssql`, `rest_api`, `odata`; `kind` = sql / api).
- Add / update / delete a datasource. SQL sources carry host, port, database, schema, user and an encrypted
  password; API sources carry a nested `api_connection` (base URL, auth type, non-secret params, write-only
  secret, default headers, private CA) instead — the serializer enforces which set each kind needs. Creating a
  datasource, or changing a secret or where a connection points, needs `manage`; renaming or changing the AI data
  exposure stays `edit`; connection values sent back unchanged don't count ([`API_DATASOURCES.md`](../API_DATASOURCES.md)).
- Test a connection, saved (`POST /datasources/{id}/test-connection/`, precise reason on failure, updates
  `connection_status`) or ad hoc before saving (`POST /datasources/test-connection/`, generic reason) — throttled.
  REST: `GET base_url + health_path`; OData: `GET $metadata`, which also detects and stores the OData version.
- One connector per source type behind `get_connector(datasource)` (`connectors/sql.py`: PostgreSQL, SQL
  Server; `connectors/api.py`: REST, OData). Nothing else branches on `db_type.code`.
- API configuration is validated at save time (`api/config.py`): https only unless the host is listed in
  `DATASOURCES_ALLOWED_PRIVATE_HOSTS`, no credentials in the URL, no credential headers, no secret-looking keys in
  the clear params, relative endpoint paths only. Every API call goes through one client (`api/http.py`, user
  agent `SourceIQ/1.0`): host guard with address pinning, same-origin redirects and next links only, six
  authentication types, byte / page / time caps, one retry on a short `Retry-After`.
- **Endpoint discovery** — `POST /datasources/{id}/discover/`: OData proposals from `$metadata` (one per entity
  set); REST proposals from an OpenAPI 3 document (URL or upload, JSON/YAML, 10 MB max). Nothing is created.
  `POST /datasources/{id}/endpoints/try/` reads the first 20 records of an unsaved endpoint configuration and
  shows the tables/columns they would become (nothing persisted); `POST .../endpoints/bulk-create/` creates the
  kept proposals all-or-nothing. Endpoint CRUD: `GET`/`POST /datasources/{id}/endpoints/`,
  `GET`/`PATCH`/`DELETE /api-endpoints/{id}/` (renaming blocked once catalogued).
- Read-only queries on an API datasource: the records behind the named tables are fetched, flattened with the
  layouts stored on their `ApiTableBinding`s, loaded into a fresh in-memory DuckDB with file / URL / extension
  access disabled, queried and discarded. The result carries a `source_sample` block (records read, whether the
  sample is complete).

## Metadata Intelligence — `catalog`, `origin_systems`

> Spec: [`CATALOG_APP.md`](../CATALOG_APP.md). Semantic model and agents:
> [`DATASOURCE_DOCUMENTATION.md`](../DATASOURCE_DOCUMENTATION.md), [`DATASOURCE_DOC_AGENTS.md`](../DATASOURCE_DOC_AGENTS.md).

- Preview a datasource's schemas/tables before introspecting (`GET /datasources/{id}/schema-preview/`), then
  introspect all or selected tables (Celery `introspect_datasource`) into `DsTable` / `DsColumn` / declared
  `TableRelation`s — idempotent: re-running refreshes structural fields only and never touches human text.
  For an API: REST structure inferred from a 500-record sample, OData structure translated from `$metadata`
  (declared foreign keys become relations); child tables get a generated relation to their parent.
- Draft business descriptions, grain, `business_entity`, `table_role`, `freshness` and value domains via AI
  (**Schema Narrator**) at six granularities (datasource / all tables / one table / a table's columns / one
  column / all columns). Drafts go to `ai_description`; a human accepts them one by one, edits them, or
  bulk-accepts every pending draft of a datasource (`pending-descriptions/`, `approve-all-descriptions/`).
- Author, correct or import descriptions manually; mark tables/columns as documented.
- Compute a per-table documentation readiness (`not_started` / `draft` / `ready`: grain, business key, relations
  acknowledged). Only `ready` tables are offered to the KPI Extractor and the Lineage Mapper; the coverage report
  scores it.
- Manage reusable SQL query configs per datasource (`SqlQueryConfig`).
- Export a datasource's catalog as raw JSON, scoped to atomic groups
  (`GET /datasources/{id}/catalog-export/?groups=ds,tables,columns,relations`) — consumed by agents.
- Remove tables profiling confirmed are (near-)empty, after a dry-run count
  (`small-tables-count/` then `delete-small-tables/`) — catalog rows only, never the source.
- Read the client's own documentation (`knowledge`) when narrating: the Schema Narrator and the Relationship
  Interpreter receive the extracted insights instead of inferring meaning from column names.

**origin_systems — reusable documentation references**

> Every install of SAP Business One has the same `OINV` table meaning the same thing, yet each project would
> document it from scratch. An **origin system** is that documentation, captured once from a real datasource and
> kept at platform level so any project, in any organization, can import it.

- Create / rename / describe / logo an origin system, and retire one (`is_active`) so it disappears from the assignment picker while staying inspectable — **super users only** (`is_superuser`, the gate Agents Studio already uses). Everyone else may only list active ones
- Capture (and re-capture) a reference's content from any datasource's catalogue — table and column documentation, grain, business entity, role, freshness, append-only. **Never profiling** (row counts, null ratios): those describe one client's data, not the system. Capture *replaces* rather than merges — a reference must describe one coherent install
- List the datasources a reference could be captured from (`GET /origin-systems/capture-sources/`) — the one legitimate cross-organization read, super-user-only, exposing names only: no host, no credential. **Only datasources that actually carry documentation** are offered, most-documented first: capturing from an empty or undocumented catalogue produces an empty reference, and on a real platform the empty ones (test fixtures, abandoned connections, freshly introspected schemas) would bury the useful ones. "Documented" means a table has a `description` **or** an `ai_description`, matching exactly what capture copies, so the count shown means the same thing as the filter that hid the rest
- Dry-run a datasource against a reference before writing anything (`GET /datasources/{id}/origin-system-match/?origin_system=`) — matched tables/columns, percentage, and a **named diagnosis** when the score is low
- Assign a reference to a datasource and import its documentation (`POST /datasources/{id}/origin-system/`), or unassign (`DELETE`) — the assignment reuses the datasource's own project-role permission, since it rewrites that datasource's catalogue. Unassigning **leaves the imported text in place**: it is that catalogue's own text by then, and wiping it silently would be worse
- **Matching is exact on schema + table + column.** It never claims a match it isn't sure of; the cost is that an install in a differently-named schema matches nothing, which the report diagnoses by name ("41 of your tables exist in the reference under schema `dbo`") instead of reporting a bare 0%
- **Imported text lands in `ai_description`, never in `description`** — the catalogue's existing rule: a human's own words are never silently overwritten, and an import is a suggestion accepted exactly like an AI-drafted one. Structured fields (grain, business entity, role, freshness) are filled **only where the target is still empty**, since they have no "suggested" counterpart to park a value in
- **Versioned, with manual re-import.** Each capture bumps `OriginSystem.version`; a datasource records the version it imported, so "the reference has moved on" is answerable — but re-capturing never rewrites client projects in the background. The owner of each datasource chooses when to re-import
- A low match (< 30% of the datasource's tables) is a **warning, not a block** — a client with many custom tables can legitimately sit low, and only they can judge

## Data Profiling — `catalog`

- Profile one table (`POST /tables/{id}/profile/`) or every table of a datasource (`profile-all/`) — Celery
  `profile_table`. One aggregate query per table: row count, null count, distinct count, min/max (skipped for types
  where they are meaningless); captured distinct values for low-cardinality columns (seeds `value_domain`); a few
  sample rows unless exposure forbids it. Exact counts; percentages computed on read.
- API tables: same statistics on a 5 000-record sample in the DuckDB sandbox, recorded in
  `profiling_data.sample_basis`; row count exact when the sample is complete, else OData `/$count` or REST
  `total_path`. At `metadata_only`, API profiling reads no record.
- Quick preview of a table's first rows (`POST /tables/{id}/quick-preview/`, read-only, capped).
- Per-datasource dashboard (`GET /datasources/{id}/dashboard/`): table/column/profiling/documentation counts —
  live-connection counts best-effort, catalog counts always.
- Project-wide profiling overview (`GET /projects/{id}/profiling/`, module `catalog`, optionally `?datasource=<id>`,
  repeatable; `catalog/profiling_views.py`): per datasource and per table, `row_count`, `profiled` (has a row
  count — the rule of the dashboard, `profile-all`'s `unprofiled` scope and Quality), `column_count`,
  `profiled_column_count`, `null_heavy_column_count` (null share ≥ `quality.HIGH_NULL_RATIO`, reported as
  `null_heavy_threshold_percent`), `documentation_status`, `is_api_child`; project totals `table_count` /
  `profiled_count`. Reads stored profiling only — no query reaches a source. No "profiled at" timestamp exists on
  the catalog, so none is returned. Column statistics stay on `GET /tables/{id}/`.

## Data Quality & Integrity — `catalog/quality.py`

- `GET /projects/{id}/quality/` (optionally `?datasource=<id>`, repeatable) returns findings computed **only from
  what introspection and profiling stored** — no query reaches a source: `table_count`, `profiled_count`,
  `not_profiled` (never profiled — reported as such, never counted as clean), `empty_tables`,
  `without_primary_key`, `mostly_null` columns (null share ≥ 50 %, worst first, with `null_percent`),
  `constant_columns` (one distinct value over a non-empty table). Findings carry table/column/datasource ids so a
  screen can link to them; the service is uncapped, callers cap.
- The same service feeds the documentation block `data_quality`. The response also carries an additive `checks`
  key (the keys above are unchanged): `rule_count`, `enabled_rule_count`, `last_run_at`, `passed` / `failed` /
  `error` (over each rule's and relation's latest result), `relations_checkable`, `relations_not_checkable`,
  `orphan_relations`.

### Configurable quality rules & referential integrity — `catalog/quality_checks.py`

Unlike the findings above, these **do query the source** — one bounded, read-only COUNT per check, always through
`run_read_only_query` (so through `validate_read_only_select`, the read-only session and a 60 s statement timeout);
nothing opens its own connection.

- `QualityRule` (`catalog` model): targets a `DsTable` and, for column rules, one of its `DsColumn`s. Types:
  `not_null`, `unique` (violations = rows in duplicate groups), `accepted_values` (`{"values": [...]}`, ≤ 200),
  `range` (`{"min", "max"}`, either may be null; numbers compare numerically, strings — e.g. dates — are coerced by
  the database), `regex` (`{"pattern"}`, PostgreSQL `~` only — **refused on SQL Server** with a pointer to `like`),
  `like` (`{"pattern"}`), table-level `row_count_min` (`{"min_rows"}`, stores the row count as `observed_value`) and
  `custom_sql` (`{"sql"}`: a single read-only SELECT returning the count of violating rows — validated by
  `validate_read_only_select` on save **and** again on every run). Also `severity` (info / warning / error),
  `is_enabled`, `description`, `created_by`. Structured types need a PostgreSQL or SQL Server source; API sources
  accept `custom_sql` only. Target and type are immutable after creation.
- Query building: SQLAlchemy Core compiled per dialect; identifiers come from the catalogue and are always quoted;
  user values are validated, then rendered as escaped literals (`'` doubled; on PostgreSQL a value holding a
  backslash becomes an `E'…'` string). COUNT is `count_big(*)` on SQL Server.
- Referential integrity: for every `TableRelation` whose two sides live in the same SQL datasource, counts non-null
  child values with no matching parent (`NOT EXISTS`); the child is `from_column` (`to_column` for `one_to_many`).
  Cross-datasource relations are reported **not checkable**, never queried.
- `QualityCheckResult`: `kind` (`rule` / `referential_integrity`), `status` (`passed` / `failed` / `error` — a
  source-side failure is an `error` result, never a 500), `violating_count`, `observed_value`, `executed_sql`,
  `duration_ms`, `triggered_by`, `checked_at`, and up to 5 `sample_values` — read **only** when the datasource's
  data-exposure policy collects values (`Policy.collects_values`; never at `metadata_only`). The last 10 results per
  rule / relation are kept.
- Endpoints (module `catalog`): `GET|POST /projects/{id}/quality-rules/` (`?datasource=` repeatable; each rule
  with its `latest_result`; POST = `edit`), `GET|PATCH|DELETE /quality-rules/{id}/` (PATCH/DELETE = `edit`),
  `POST /quality-rules/{id}/run/` (`run`, synchronous, returns the result),
  `POST /datasources/{id}/quality-checks/run/` (`run`, 202 — Celery task `catalog.tasks.run_quality_checks`: every
  enabled rule then every checkable relation of the datasource, sequentially), `GET /projects/{id}/quality-checks/`
  (`{rules: [...], relations: [{relation_id, child, parent, checkable, not_checkable_reason, latest_result}]}`).
  A refused rule answers 400 with a readable `detail` and per-field messages under `fields`.
- No audit event: the audit trail records access-control events, and no comparable execution (SQL preview,
  profiling) is audited either.

## Relationship Discovery — `catalog`

- Detect relations from declared foreign keys at introspection (`source = generated`); define one manually;
  import relations from CSV (`POST /relations/import/`, names resolved to real columns, per-row errors returned).
- Classify each relation's role in the source (fact-to-dimension / dimension hierarchy / lookup /
  self-referencing) via AI (**Relationship Interpreter**, Celery `interpret_relations`, run automatically after
  introspection or import; confidence capped when a side's `table_role` is undocumented).
- Validate or reject a relation, one by one or all of a table's (`relations/validate-all/`).
- **Project-wide list** — `GET /projects/{id}/relations/` with filters `?datasource=<id>` (either side,
  repeatable), `?validated=true|false`, `?source=generated|manual|imported` (unknown value → 400
  `invalid_source`); each row names both sides' datasource.

## SQL Intelligence — `sqldev`

> Full spec: [`SQL_DEV.md`](../SQL_DEV.md).

- Create a worksheet on one datasource; it is named "Query n" from `table_seq`, a counter per (project,
  datasource) assigned once at creation (serialised per project), never renumbered — archived worksheets keep
  their number. Read-only over the API.
- Narrow the datasource to a per-worksheet set of relevant tables (`relevant_tables`), AI-seeded on the first
  turn by a relevance filter (`suggest-tables/` re-runs it), freely editable; only these tables reach the prompt.
- Draft and refine SQL in the datasource's own dialect (PostgreSQL, T-SQL, or DuckDB over flattened API data —
  `dialect_code` / `dialect_name` come from the connector) through a chat with real history (`QueryExecMessage`);
  the prompt also carries the client-documentation rules relevant to the selected tables (`related-knowledge/`
  shows exactly which).
- Flag identifiers in generated SQL that resolve to no catalogued table — a warning, never a silent drop.
- Author or edit SQL by hand.
- Preview synchronously against the datasource itself (read-only guard, 1000-row cap, timeout).
- Lifecycle `draft` → `generated` → `final` (or `failed`); `final` requires a successful preview of the current SQL,
  and editing a final worksheet's SQL reverts it to `generated`.
- **Table-level lineage** — `GET /query-execs/{id}/lineage/`: the catalogued tables the current SQL reads
  (`sql_lineage.resolve_table_refs`), plus `unresolved` and `ambiguous` references. Parsed, never executed.
  **Column-level lineage** on the same endpoint (`column_lineage.py`, sqlglot, `SQL_DEV.md` §7.1): `columns` (each
  output column ← its source columns, `direct`/`derived`) and `column_lineage` (`status` ok/partial/failed/empty,
  `error`, `warnings`). `*` expanded against the catalog; CTEs, subqueries, UNIONs and aliases traced; ambiguous or
  unknown sources reported as such, never guessed; a parse failure is reported and leaves the table keys intact.
- **Views, stored procedures and functions** (`SQL_DEV.md` §18) — `POST /datasources/{id}/routines/scan/` (`run`)
  queues `sqldev.tasks.scan_routines`: the connector's `list_routines()` reads every definition through the
  read-only path (PostgreSQL `pg_get_viewdef` / `pg_get_functiondef`, SQL Server `sys.sql_modules`; API sources
  unsupported, `400`), `routine_analysis.analyse_definition` reads it statically — tables read, tables written
  (INSERT/UPDATE/DELETE/MERGE/TRUNCATE/CREATE TABLE, T-SQL SELECT INTO), procedures called, warnings for dynamic
  SQL — and `SourceRoutine` rows are synced (`RoutineScan` keeps the outcome). Nothing is executed.
  `GET /datasources/{id}/routines/` lists them with references resolved against the catalog (never guessed);
  `GET /routines/{id}/` serves one with its definition. Views also carry their column lineage (computed at scan
  time, ids re-read from the catalog when served).
- Archive / unarchive a worksheet (soft delete; an archived worksheet answers 404 everywhere except
  archive/unarchive, and is excluded from lineage, the dashboard and documentation).

## Data Lineage — `projects`, `kpis`, `sqldev`

- `GET /projects/{id}/lineage/` (module `catalog`): for every non-rejected, non-archived KPI, the source columns
  that compute it (column, table, datasource, role, aggregation — from `KpiMetricLineage`); for every final,
  non-archived worksheet, the source tables its SQL reads (`sql_lineage.extract_table_refs` /
  `resolve_table_refs`: regex FROM/JOIN extraction, CTE names dropped, schema-qualified names matched exactly, a
  bare name matched only when unique — otherwise reported as ambiguous, never guessed) plus its column lineage
  (`columns`, `column_lineage` — see SQL Intelligence); `routines`: every view,
  procedure and function scanned from the project's sources, with the tables it reads and writes (resolved the
  same way), and `routine_scans`: one scan state per datasource (`supported` false for API sources).
- Per-worksheet lineage and the routine scan: see SQL Intelligence.

## Knowledge Graph — `projects/graph.py`

- `GET /projects/{id}/graph/` (module `catalog`, view; read-only): the project as `{nodes, edges, truncated}`,
  assembled on each request from links the catalog already holds — no graph store, no query to a source.
- Nodes (`id` = `"<kind>:<pk>"`, plus `ref_id` and `label`): `datasource` (`db_type`, `source_kind`); `table`
  (`row_count`, `profiled`, `column_count`, `documentation_status`, `datasource`); `kpi` (non-rejected,
  non-archived; `status`); `query` (final, non-archived worksheets, labelled "Query n"; `unresolved`, `ambiguous`);
  `insight` (`DocInsight` accepted or draft — never rejected — linked to a table directly or through its column;
  `insight_kind`, `status`, `statement`, `column`, `document`). Datasources and tables are the backbone; a KPI, a
  query or an insight appears only when it links to a table in the graph.
- Edges: `contains` (datasource → table), `relation` (table → table in `TableRelation` direction; `relation_id`,
  `validated`, `relation_type`, `from_column`, `to_column`), `measures` (KPI → table, one per KPI and table, from
  `KpiMetricLineage`; `columns`, `roles`), `reads` (query → table, `sql_lineage.resolve_table_refs` — parsed, never
  executed), `describes` (insight → table).
- Filters: `?datasource=<id>` (repeatable — tables of those datasources and what links to them; a relation needs
  both ends kept), `?kinds=` (comma-separated or repeated; unknown kinds ignored, none valid = every kind). Every
  returned edge joins two returned nodes.
- Capped at `GRAPH_NODE_CAP` (500) nodes, kept backbone first (datasources, tables, KPIs, queries, insights);
  past the cap `truncated` is true and dropped nodes take their edges with them.

## AI Analysis — `llm`, `kpis`, agents

**llm — provider configuration and client**
- Configure a project's providers (Claude, ChatGPT, Azure OpenAI — the latter with endpoint, deployment and API
  version) with an encrypted, write-only key; activate / deactivate; default model per provider.
- Common client (`llm/client.py`): `generate_structured` (JSON-object output, markdown fence stripped, invalid JSON
  logged and raised as `LLMError`; images optional for vision) and `generate_text_stream` (token streaming for chat
  replies), used by every agent. Details: [`AZURE_OPENAI.md`](../AZURE_OPENAI.md).
- Log every call, success or failure, in `LLMCallLog` (task, scope, provider/model, prompt/response, tokens,
  duration, status, user, optional `workflow_run_id`). Filterable list (date range, task, provider, user, status)
  with a `filter-options/` endpoint; `(scope_type, scope_id)` resolved to a name and link at read time
  (`scope_resolver.py`), `(None, None)` when the target is gone.

**kpis — business rules & KPIs** ([`KPI_PROCESSING.md`](../KPI_PROCESSING.md))
- List KPI domains (seeded); upload a business document (Word / PDF / Excel); extract its text (Celery,
  `extraction_status`, honest failure reason).
- Extract structured KPIs via AI (**KPI Extractor**) with a verbatim `source_excerpt` and duplicate detection
  (`duplicate_of`, resolved by accept / merge / discard).
- Create / edit KPIs manually; validate or reject them — `validated` requires at least one `KpiMetricLineage` row,
  enforced server-side.
- Link a KPI to the catalog columns, role and aggregation that compute it (`KpiMetricLineage`), suggested
  synchronously via AI (**Lineage Mapper**) and editable.
- Archive / unarchive a KPI (soft delete, orthogonal to `status`; archived KPIs are hidden and excluded from the
  dashboard, lineage, documentation and the duplicate check).

**Agents** — `agents_studio`, `agents_workspace`, `agents_runtime`, `agents_realtime`
- Build agent workflows on a visual canvas (typed nodes and edges, DAG validation except `repeat_until` back
  edges), version them with restorable snapshots, start from templates, keep regression test cases, store
  encrypted project secrets for HTTP Tool nodes. Spec: [`AGENT_BUILDER.md`](../AGENT_BUILDER.md).
- Chat with an active agent on a datasource (Agents Workspace); each message runs the workflow on the LangGraph
  engine (Celery), with live events over WebSocket, human interruption (`ask_user`, `project_intervention`) and
  resume. Spec: [`AGENTS_ENGINE.md`](../AGENTS_ENGINE.md).
- Agent nodes reach sources only through the same guards: `execute_query` uses `run_read_only_query`; `http_tool`
  is http/https only, no redirects, bounded timeout and body, private/loopback/link-local targets refused, optional
  domain allowlist.
- Autonomous agents under a versioned **charter** (objective, granted tools, data scope, hard budgets on
  iterations / tool calls / tokens / cost / wall-clock, adversarial critique, escalation to an Ops inbox, cancel /
  resume, evaluation cases). Spec: [`AUTONOMOUS_AGENT.md`](../AUTONOMOUS_AGENT.md).

## Knowledge (client documentation) — `knowledge`

> Full spec: [`DATASOURCE_KNOWLEDGE.md`](../DATASOURCE_KNOWLEDGE.md). Input side; `documentation` is the output side.

- Attach documentation to a datasource: file upload (PDF, Word, Excel, CSV, text, Markdown, HTML), a URL, or
  pasted text; ingest an image (ERD screenshot, photographed data dictionary) by transcribing it to Markdown
  through the LLM's vision path.
- Fetch a URL server-side under strict guardrails: http/https only, every resolved IP checked against
  private / loopback / link-local / reserved ranges, **every redirect hop re-validated**, bounded size and
  timeout, one URL = one page.
- Extract text deterministically per format (tables kept as Markdown; a scanned PDF is refused with a reason),
  then slice it into sections (headings start a section, a table is never cut without its header, a section
  never spans two PDF pages).
- Analyze sections into typed **insights** via AI (**Document Analyst**): kind (glossary / business rule / join
  rule / grain / calculation / constraint / quality caveat / naming convention / KPI definition / ingestion rule /
  other), a verbatim quote, usage tags (`catalog_doc`, `relationships`, `kpi`, `sql_dev`, `deliverable`, `other`
  — fixed enum, each consumed by a real agent) and a proposed target table/column.
- Resolve the proposed target **in Python, after the model answers** (exact, case-insensitive, then bare table
  name when unique); an ambiguous name stays unresolved and an unresolved one caps confidence server-side.
- Drop any insight whose quote can't be found in its source section.
- Review insights: accept / edit / reject; re-analysis clears only `draft` insights.
- Feed insights to every downstream agent through one helper (`context.insights_block`: budget, accepted-first
  ordering, dedup, provenance, `UNVERIFIED` labels); allow or forbid unreviewed insights per datasource
  (`use_unreviewed_insights`, on by default); report truncation when a document exceeds the insight cap.

## Documentation & Reporting — `documentation`

> Full spec: [`DOCUMENTATION_MANAGEMENT.md`](../DOCUMENTATION_MANAGEMENT.md). **No LLM call**: pure assembly of
> data already in the project.

- **Pointer vs snapshot.** A `Document` is a live view whose `DocSection`s point at data through id lists in
  `config` (a stale id is ignored at build). A `DocSnapshot` is an immutable, versioned freeze — the only thing
  exported: build → snapshot → export.
- **Built-ins** defined in `apps/documentation/seeds.py`, seeded globally (`project=None`, `is_builtin`) by
  migration `0002`, clonable per project: themes `sourceiq_default`, `corporate_navy`, `minimal_mono`,
  `executive_slate`; templates `executive_summary`, `technical_reference`, `data_dictionary`,
  `kpi_specification`, `handover`, `blank`.
- **Documents & sections API** (`doc-documents` / `doc-sections`, namespaced away from `kpis` documents): list,
  create from template, rename, archive, deep-clone; section create / update / delete / transactional reorder.
  `view` to read, `edit` to write, `approve` to build (building publishes a version).
- **Build & preview.** `POST .../build/` resolves every included block via its collector into
  `DocSnapshot.content`; `GET .../preview/?live=1` renders without persisting. Collectors use explicit field
  allow-lists; heavy blocks cap and report what they truncated.
- **Block catalogue** (every type has a collector, an HTML partial and a DOCX writer — asserted by tests): cover,
  toc, rich_text, page_break, project_overview, datasource_overview, catalog_summary, catalog_table_list,
  catalog_table_detail, catalog_relations, catalog_erd, data_quality (via `catalog/quality.py`),
  datasource_documents, doc_insights, kpi_catalog, kpi_lineage, kpi_source_documents, sql_queries (final,
  non-archived worksheets grouped by datasource, named "Query n", with their dialect), agent_workflows, glossary,
  coverage_report, appendix_raw (catalog export JSON per datasource, capped).
- **Coverage** (`GET /projects/{id}/documentation-coverage/`): tables missing description / grain / business
  entity, columns missing description, unvalidated relations, validated KPIs without lineage — warns, never blocks.
- **Diagrams** (`diagrams.py`): deterministic inline SVG — ERD from the catalog (capped at 40 tables) and agent
  workflows reusing the canvas positions; names XML-escaped. Word gets the same graph as an edge table.
- **Exports** (Celery `render_export`, status polled): PDF (WeasyPrint), Word (python-docx, rendered from the
  snapshot JSON with real styles, tables and a native TOC) and HTML; `md` rejected with a 400. Download via
  `GET /doc-exports/{id}/download/`.
- **FR / EN labels** frozen into each snapshot; user content is never translated.

---

## Roles and permissions — `authz`, `audit`

Full specification: [`ROLES_AND_PERMISSIONS.md`](../ROLES_AND_PERMISSIONS.md). Project modules: `dashboard`,
`datasources`, `catalog`, `kpis`, `sqldev`, `documentation`, `agents_studio`, `agents_workspace`,
`project_settings`; organization modules: `org_settings`, `org_members`, `org_projects`, `org_billing`, `org_audit`.

- **Reading your own grid.** `GET /projects/{id}/my-permissions/` and
  `GET /organizations/{slug}/my-permissions/` return `{modules, roles, source}` —
  the resolved grid, the caller's role codes, and *why* they have it
  (`role` / `organization` / `superuser`), which is what answers "why can I see
  this?" without a database dig. An empty grid answers **404**, never an empty
  object: the endpoint meant to hide a project must not confirm it exists.
  `ProjectSerializer` also carries `my_permissions`, so the app shell builds its
  navigation without a second round trip.
- **Module catalogue.** `GET /authz/catalog/` lists the modules per scope (in
  sidebar order) and the five verbs with their labels. Served by the API rather
  than duplicated in TypeScript: a module added in Python becomes configurable
  without a frontend release.
- **Role administration.** `organizations/{slug}/role-profiles/` and
  `projects/{id}/role-profiles/` — full CRUD. Listing merges the platform
  templates with the caller's own custom roles; creation accepts either a full
  profile or `{clone_from, code, name}`, and cloning is the documented path
  (a grid is never built from nothing). Templates are read-only (**403**
  `role_profile_builtin`); deleting a role somebody still holds is a **409**
  `role_profile_in_use` carrying `assignment_count`. Writes require the
  `manage` verb, a rung above the `edit` that changes *who* holds a role.
- **Hardening (opt-in, per organization).**
  `GET organizations/{slug}/role-profiles/recommended/` computes what moving to
  the recommended grids would change — per role, the grid diff and how many
  people it affects — and **writes nothing**. `POST` with `{"confirm": true}`
  applies exactly that plan by cloning each role into the organization and
  repointing its assignments; the platform templates keep the default
  behaviour, so the baseline remains readable. Applying twice is a
  no-op.
- **Inherited access.** `GET organizations/{slug}/inherited-access/` lists the
  people who read a project without holding any role on it (access inherited from
  an organization membership), per person, with the projects they reach. `POST` revokes it (all of them, or the
  given `membership_ids`) by switching those memberships to the
  `member_scoped` template. Organization owners and admins are never affected.
- **Access review.** `GET organizations/{slug}/access-review/` returns one row
  per (user, target, module, verbs, **source**), where `source` distinguishes a
  granted role from access nobody granted on purpose. `?export=csv` returns the
  same rows as a CSV attachment (`?format=` is reserved by DRF — do not use it).
  Deterministically ordered, so two exports of an unchanged organization are
  byte-identical and therefore diffable. Gated on `org_audit`, not
  `org_members`: an `auditor` must be able to produce it without being able to
  change anything.
- **Audit.** Every profile change records the **grid diff** (`grid_before` /
  `grid_after`), and every grant/revocation of a project role or organization
  membership records who, what and when.
  `GET organizations/{slug}/audit/` reads the trail back — filterable by
  `event`, `actor` and `project`, and the response also names the event kinds
  actually present in that organization so a filter never offers an option
  that returns nothing. Gated on `org_audit`. **Read-only at every layer**: the
  model is append-only, the view is a plain `ListAPIView` with no write
  handler, and `/admin/` refuses to add, change or delete an event — a test
  gives a caller every verb on the module and still expects 405.

**Scope note on role administration.** Both role-profile viewsets *list* more
than they may *write*: the project one also shows the organization's roles,
because those are assignable there. Writes re-check ownership
(`assert_writable`), so editing an organization-wide role from a project
answers **403** `role_profile_foreign` — otherwise a project manager could
change what a role means for every other project. The serializer's `editable`
flag mirrors that same rule, so the screen never shows a Save button the API
will refuse.

**Reading a project is not reading its settings.** `GET /projects/{id}/` is
guarded by `ProjectAccessPermission`, not by the `project_settings` module: the
app shell loads it on every navigation, and four of the eight recommended roles
have no business in the settings. A read needs *some* access to the project, a
write needs `project_settings: edit`.

---

## Cross-cutting concerns (all apps)

- JWT authentication on every endpoint.
- Two-level permission checks: organization membership (tenant boundary), then a **module × verb** grid resolved
  from the caller's roles (`HasModulePermission`). Verbs: `view`, `edit`, `run` (executions: LLM calls,
  source-database access, agent runs), `approve` (validation / publication), `manage` (module configuration and
  secrets). Missing `view` → **404**; missing the attempted verb → **403** plus an `authz.denied` audit event.
- Organization-scoped queryset filtering against cross-tenant leaks.
- Throttling: global anonymous / user rates plus `login`, `register` and `connection_test` scopes.
- Consistent JSON errors (`{"detail": ..., "code": ...}`); OpenAPI schema consumed by the frontend.
