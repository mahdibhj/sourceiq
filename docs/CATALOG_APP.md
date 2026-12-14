# Catalog App

> The `catalog` app introspects a connected `DataSource`, profiles it, and documents it — structurally
> (automatic) and semantically (AI-assisted). This document covers introspection and profiling mechanics,
> relations, readiness, data-quality checks, the complete API, and the Catalog Explorer frontend. The AI
> agents that draft the semantic layer (Schema Narrator, Relationship Interpreter) are specified in
> [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1–2; both are built and use the shared `llm` app.

## 1. Relationship to other docs

| Doc | Owns |
|---|---|
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | Canonical field list/types for `DsTable`/`DsColumn`/`TableRelation`/`SqlQueryConfig` — not restated here |
| [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) | Why the semantic fields (`grain`, `table_role`, …) exist, how they are used downstream, and the readiness checks (§5) |
| [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1–2 | Schema Narrator / Relationship Interpreter agent behaviour in detail |
| [`DATA_FLOW.md`](./DATA_FLOW.md) §4 | The per-datasource data-exposure level that limits what profiling reads |
| **This doc** | Introspection mechanics, profiling mechanics (exact stats, SQL, storage shape), full API, Catalog Explorer frontend |

---

## 2. Introspection (deterministic)

**Purpose.** Populate `DsTable`/`DsColumn` structurally, and detect FK-shaped relationships into `TableRelation` (`source=generated`).

**Mechanics.** One SQLAlchemy `Inspector` per `DataSource`, dialect selected from `DBType.driver` (seeded: `postgresql+psycopg2`, `mssql+pymssql`). For each selected schema/table: `get_columns()` → `DsColumn` (`name`, `data_type` normalized to a short string, `ordinal_position`, `is_nullable`), `get_pk_constraint()` → `is_primary_key`, `get_foreign_keys()` → `TableRelation` rows (only resolved when *both* ends of the FK were selected for introspection — an FK pointing at a table that wasn't introspected is skipped, not partially recorded).

**Selection is explicit, not "introspect everything."** Triggering introspection is a two-step flow:
1. `GET /api/v1/datasources/{id}/schema-preview/` — a **read-only** listing of every schema and table name the connection can see (via `inspector.get_schema_names()`/`get_table_names()`, filtering out system schemas like `information_schema`/`pg_catalog`/`sys`). Creates no rows — safe to call just to check what a datasource exposes.
2. `POST /api/v1/datasources/{id}/introspect/` with `{"tables": [{"schema_name", "table_name"}, ...]}` — introspects exactly those tables (their columns, and any FK relations where both ends are in the set). The frontend's picker dialog computes this list from checkboxes — "select all in DB", "select all in a schema", and individual tables are all different checkbox states; the backend only ever sees an explicit list.

The preview is both a feature (you may only want to document part of a large OLTP schema) and a diagnostic: if it shows zero tables, the problem is schema/connection configuration, not the frontend.

**Idempotency.** Re-running introspection **upserts structural fields only** (`get_or_create` by the existing `unique_together` keys, then update only `data_type`/`ordinal_position`/`is_nullable`/`is_primary_key`) and **never touches semantic fields** (`description`, `grain`, `table_role`, …). Introspection is safely re-runnable after schema drift without clobbering documentation work — the deterministic-side equivalent of the "draft, never decide" rule [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) applies to the agents.

**The submitted `tables` list is the complete desired set — deletion as well as addition.** `POST .../introspect/` deletes any `DsTable` of the datasource that isn't in the submitted list (cascading to its columns/relations/`ai_description`/`description`/etc. — irreversible), before (re-)introspecting whatever was submitted. The picker is therefore a real sync mechanism. Because this is destructive, the frontend pre-checks every already-introspected table when the picker opens (`GET .../tables/`, deliberately **unpaginated** — see `DataSourceTablesViewSet` — so the picker and Tree always see every existing table) and requires an explicit second confirmation step, listing exactly which tables will be deleted, before submitting a selection that unchecks a pre-existing table. `POST .../introspect/` returns `deleted_count` alongside `status`.

**API datasources.** For a REST or OData datasource the picker lists endpoints, not tables, and one endpoint produces several tables (its root plus a child table per nested array). A table read from an API therefore counts as selected when its endpoint is — otherwise every re-introspection would delete the child tables and the documentation written on them (`_endpoint_key` in `views.py`). Introspection itself goes through the datasource's connector: see [`API_DATASOURCES.md`](./API_DATASOURCES.md). Profiling an API table produces the same statistics in the same shape, computed on a sample and marked with `profiling_data.sample_basis`; the Schema Narrator is told when statistics describe a sample.

---

## 3. Data profiling (deterministic)

**Purpose.** Quantify data quality and shape — for humans reviewing a table, and as direct input to the Schema Narrator's classification heuristics ([`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1.1: low `distinct_count` → `status_flag` candidate; profiling stats are in that agent's prompt).

Implementation: `apps/catalog/profiling.py`, invoked through the connector's `profile_table`.

### 3.1 What gets computed

Per table (`DsTable`, stored in `row_count` + `profiling_data`):

| Stat | Field | Notes |
|---|---|---|
| Row count | `DsTable.row_count` | `SELECT COUNT(*)` |
| Sample rows | `DsTable.profiling_data.sample_rows` | Up to 10 real rows (`SAMPLE_ROW_COUNT`), read-only fetch — the same sample the Schema Narrator reads ([`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1) |

Per column (`DsColumn.profiling_stats`):

| Stat | Field | Notes |
|---|---|---|
| Null count | `null_count` | Absolute count, always computed |
| Distinct count | `distinct_count` | Absolute count; omitted for types that reject `DISTINCT` (§3.2) |
| Min / max | `min`, `max` | Any orderable type; omitted for types where `MIN`/`MAX` isn't meaningful (JSON, binary, boolean, UUID, and the SQL Server LOB types in §3.2) |
| Distinct values | `distinct_values` | **Only populated when `distinct_count` ≤ `DISTINCT_VALUES_THRESHOLD` (20)** — the list the Schema Narrator turns into `value_domain` |

**What profiling keeps depends on the datasource's data-exposure level** (`DataSource.llm_data_exposure`, see [`DATA_FLOW.md`](./DATA_FLOW.md) §4). At `metadata_only`, the three value-bearing items above — `sample_rows`, `distinct_values`, `min`/`max` — are **not collected**: the sample-row `SELECT` and the second, distinct-values pass are never issued, and `MIN`/`MAX` results are not stored. The counts (`null_count`, `distinct_count`) stay at every level, because a count describes the shape of the data without disclosing its content. The strictest setting is also the fastest, since it issues two fewer query passes per table.

**Percentages are never stored.** `null_percentage` and `distinct_percentage` are computed wherever they're displayed — a `SerializerMethodField` on the backend (`null_count / DsTable.row_count`), or client-side — from `null_count`/`distinct_count`/`row_count`. Storing a derived percentage would create a second source of truth that can drift from the counts; storing only the raw counts makes that impossible by construction.

### 3.2 Implementation — one query per table, not per stat

Naively, profiling N columns with 3 stats each is `3N + 1` queries per table. Instead, profiling issues **one aggregate query per table** with one set of aggregate expressions per column:

```sql
-- PostgreSQL
SELECT
  COUNT(*)                                   AS row_count,
  COUNT(*) - COUNT(customer_id)              AS customer_id_null_count,
  COUNT(DISTINCT customer_id)                AS customer_id_distinct_count,
  MIN(customer_id)                           AS customer_id_min,
  MAX(customer_id)                           AS customer_id_max,
  COUNT(*) - COUNT(order_date)               AS order_date_null_count,
  COUNT(DISTINCT order_date)                 AS order_date_distinct_count,
  MIN(order_date)                            AS order_date_min,
  MAX(order_date)                            AS order_date_max
FROM "public"."orders";
```

The same query against SQL Server differs only in identifier quoting (`[dbo].[orders]` instead of `"public"."orders"`) — the query is built with SQLAlchemy against the datasource's engine, so the dialect is a fact of the connection, never inferred. A second, narrower query fetches `distinct_values` only for the columns whose first-pass `distinct_count` came back at or under the threshold (which columns qualify is only known once the first query returns).

**SQL Server type exceptions.** Since this is one aggregate query per table, a single unsupported column would fail profiling for the *entire* table. SQL Server's `ntext`/`text`/`image`/`xml` types reject `DISTINCT`, plain `COUNT(column)`, and `MIN`/`MAX` ("Operand data type ntext is invalid for count operator") — permitting only `IS NULL`/`LIKE` — so `null_count` for these types is computed via `SUM(CASE WHEN col IS NULL THEN 1 ELSE 0 END)` instead of `COUNT`, and `distinct_count`/`MIN`/`MAX` are omitted (`_SKIP_DISTINCT_TYPES`/`_SKIP_MIN_MAX_TYPES` in `profiling.py`). Separately, `varbinary`/`binary` values come back as Python `bytes` (hex-encoded before storage, truncated to the first 32 bytes plus the total size so photos and documents don't bloat the catalog or LLM prompts) and `TIME` values as `datetime.time` (ISO-formatted), since `profiling_data`/`profiling_stats` are `JSONField`s.

**SQL Server CLR types.** `geography`, `geometry` and `hierarchyid` are registered with SQLAlchemy's SQL Server dialect (`apps/catalog/mssql_types.py`). Spatial columns get a null count only and their sample values are read as WKT (`.STAsText()`); `hierarchyid` values are read as their path (`/1/2/`) and profiled like text. Profiling selects from a table alias, because a method call on a four-part `schema.table.column` name is parsed as a remote function call. Any column type SQLAlchemy cannot recognise gets a null count only, so one exotic column never fails a whole table.

**Type labels.** `DsColumn.data_type` is compiled with the source's own dialect, without collation (`NVARCHAR(max)`, not `NVARCHAR COLLATE "…"`).

**No silent approximation.** Profiling always runs the **exact** counts — no sampling or approximate distinct-count math on SQL datasources. Profiling numbers feed both human trust decisions and agent classification; an approximate "distinct_count ≈ 18" is worse than a slow-but-exact 20 in that context. If a specific datasource needs a cheaper strategy, `SqlQueryConfig` (`purpose=profiling`) is the documented place for a hand-written override.

### 3.3 Example — a documented table end to end

```json
{
  "id": 42,
  "schema_name": "public",
  "table_name": "orders",
  "row_count": 15234,
  "documentation_status": "ready",
  "description": "Order line items placed by customers.",
  "description_source": "manual",
  "ai_description": "Represents individual line items within customer orders, tracking product, quantity, and pricing.",
  "grain": "One row per order line item",
  "table_role": "transaction",
  "columns": [
    {
      "name": "status",
      "data_type": "varchar",
      "description": "",
      "ai_description": "The current fulfillment state of this order line item.",
      "profiling_stats": {
        "null_count": 0,
        "null_percentage": 0.0,
        "distinct_count": 3,
        "distinct_percentage": 0.02,
        "distinct_values": ["pending", "shipped", "cancelled"]
      },
      "value_domain": ["pending", "shipped", "cancelled"]
    },
    {
      "name": "quantity",
      "data_type": "integer",
      "description": "Quantity of this product ordered.",
      "profiling_stats": {
        "null_count": 4,
        "null_percentage": 0.03,
        "distinct_count": 47,
        "distinct_percentage": 0.31,
        "min": 1,
        "max": 250
      }
    }
  ]
}
```

`null_percentage`/`distinct_percentage` are the serializer's computed fields, not stored ones — shown as the API response renders them. The two descriptions illustrate both states a table/column can be in: the table's `description` has been accepted and reworded by a human (it reads differently from `ai_description`, which reflects the latest Schema Narrator run); the `status` column hasn't been accepted yet (`description` empty, `ai_description` waiting as a suggestion) — see [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1 for why the two fields are separate.

---

## 4. Relations detection & classification

Detection (`get_foreign_keys()`, per §2) is deterministic; classifying what a detected relation *means* (`relationship_role`) is the Relationship Interpreter agent — full spec in [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §2. Manual relation authoring and CSV import write `TableRelation` rows the same way detection does, with `source=manual`/`imported` instead of `generated` — same model, same downstream classification step.

Implementation: `apps/catalog/relationship_interpreter.py`. It is chained automatically, with no standalone endpoint or button (§8): `introspect_datasource` enqueues one `interpret_relations(table_id)` task per introspected table once structural detection finishes; `RelationImportView` does the same for every table touched by a successful CSV row.

- **Idempotent by default** — only relations still at `relationship_role=unknown` are (re-)classified (unless `force=True`), so calling it from both ends of a shared relation never double-classifies or clobbers a human's manual edit on a later re-introspection.
- **Self-referencing FKs** (`from_column.ds_table_id == to_column.ds_table_id`) are classified structurally, never by the model; the model is never allowed to return `self_referencing` itself.
- **Confidence cap.** When `table_role` isn't documented on one or both sides, the agent still classifies but its `confidence` is hard-capped at 0.4 server-side (`_UNDOCUMENTED_CONFIDENCE_CAP`), not just requested in the prompt.
- **Readiness refresh.** Classifying a relation re-saves both `DsTable`s it touches, since `documentation_status` is only recomputed on `DsTable.save()` — otherwise a table that read `ready` before an agent-drafted (unvalidated) classification appeared would keep reading `ready` instead of dropping to `draft` pending human review.

## 5. Readiness

Computed in `apps/catalog/readiness.py` on every `DsTable.save()`, following [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) §5:

- `has_grain` — `grain` is set;
- `has_business_key` — at least one column `is_primary_key`;
- `relations_acknowledged` — every relation touching the table is either validated or still `unknown`.

All three true → `ready`. Otherwise `draft` if any documentation effort has started (`grain`, `ai_description`, or a `table_role` other than `unknown`), else `not_started`. There is no "measure identified" check: `DsColumn` carries no structured column role, so there is no deterministic field to base it on.

---

## 6. Permissions

Every catalog view declares `permission_classes = (HasModulePermission(Module.CATALOG),)` and is scoped to the datasource/table's project. The required verb follows the request: reads need `catalog: view`, writes `catalog: edit`; introspection, profiling, narration and quality-check runs need `catalog: run`; bulk-approving AI descriptions needs `catalog: approve`. The role → permission grid is in [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

---

## 7. API

All paths are under `/api/v1/`.

### Introspection, dashboard, profiling

| Method & path | Purpose |
|---|---|
| `GET datasources/{id}/schema-preview/` | Read-only: list every schema/table the connection can see, for the introspection picker. Creates no rows |
| `POST datasources/{id}/introspect/` | Introspect an explicit, complete selection. Body: `{"tables": [{"schema_name", "table_name"}, ...]}` — required, non-empty. Any existing `DsTable` not in this list is deleted (cascading) before the listed tables are (re-)introspected. Returns `{"status": "queued", "deleted_count": N}` |
| `GET datasources/{id}/dashboard/` | Datasource Dashboard tab stats — schema/table counts (best-effort, from a live `schema-preview` read), introspected/profiled/empty table counts, narrated table/column counts, total and 100%-null column counts, relations detected/acknowledged/pending |
| `POST datasources/{id}/profile-all/` | Bulk-trigger profiling. Body: `{"scope": "all"}` (every introspected table) or `{"scope": "unprofiled"}` (only `row_count IS NULL`). Returns `{"status": "queued", "count": N}` |
| `GET datasources/{id}/small-tables-count/` | Read-only preview for the "Delete tables with few rows" dialog — `?max_rows=X` (default 0) returns `{"count": N}`, the number of tables that threshold would delete |
| `POST datasources/{id}/delete-small-tables/` | Synchronous bulk-delete of every introspected table profiling has confirmed has at most `max_rows` rows. Body: `{"max_rows": X}`, default 0 (empty tables only). Inclusive (`row_count <= max_rows`); a never-profiled table (`row_count IS NULL`) is left alone. Cascades to the table's `DsColumn`/`TableRelation` rows. Returns `{"count": N}` |
| `GET datasources/{id}/tables/` | List `DsTable` (unpaginated) |
| `GET datasources/{id}/catalog-export/?groups=ds,tables,columns,relations` | Raw JSON export of the datasource's catalog, limited to the requested groups (an omitted group is absent from the response). Each group is flat — `columns` lists every column of the datasource, not nested under `tables`. Used by the Agents Studio Catalog Data node; the group-building logic lives in `services.build_catalog_export` |
| `GET tables/{id}/` | Detail — columns, relations, readiness, profiling (as in §3.3), with the data-exposure policy applied to what it returns |
| `PATCH tables/{id}/` | Manual edits to any documented field, including accepting `ai_description` into `description` (client sends back the `ai_description` text, `description_source: generated`) |
| `POST tables/{id}/profile/` | Queue profiling for one table. Returns `{"status": "queued"}` (202); the client polls `GET tables/{id}/` for fresh `profiling_stats`/`profiling_data` |
| `POST tables/{id}/quick-preview/` | SQL Studio's "Select top 100 rows" — synchronous, read-only through `run_read_only_query`; nothing is persisted |
| `GET projects/{id}/profiling/` | Project-wide profiling coverage (Data Profiling screen). Reads stored profiling only — no query reaches a datasource |

### AI documentation (Schema Narrator) — six granularities

| Method & path | Purpose |
|---|---|
| `POST datasources/{id}/narrate/` | **Describe datasource** — a summary synthesized from already-documented tables (not a fresh source read); errors if no tables are introspected yet |
| `POST datasources/{id}/narrate-tables/` | **Describe all tables**. Body: `{"force": false}` (default) skips tables with non-empty `ai_description`; `{"force": true}` describes every table |
| `POST tables/{id}/narrate/` | **Describe one table** — always runs, regardless of current status. Columns confirmed 100% null are left out of the columns given to the prompt |
| `POST tables/{id}/narrate-columns/` | **Describe all of a table's columns** — one LLM call covering every column of that table. Columns profiling has confirmed are 100% null (`null_count == row_count`) are excluded from the call and get a fixed placeholder `ai_description` instead |
| `POST columns/{id}/narrate/` | **Describe one column** — the same task as above with a single-column filter. An explicit single-column request is *never* filtered by the 100%-null check |
| `POST datasources/{id}/narrate-columns/` | **Describe all tables' columns** — one `narrate-columns`-equivalent task per table (each subject to the 100%-null exclusion). Body: `{"force": false}` (default) skips tables whose columns are all described; the 100%-null placeholder counts as described |

All six are async (Celery) and return `{"status": "queued"}` (bulk variants also return `"count"`); an optional `provider` selects the LLM provider. Every call is logged to `LLMCallLog` regardless of outcome — see `apps/llm/` and the project Settings → AI Logs tab.

| Method & path | Purpose |
|---|---|
| `GET datasources/{id}/pending-descriptions/` | Every table and column of the datasource with a non-empty `ai_description` but empty `description` — an AI draft never reviewed. Returns `{"tables": [...], "columns": [...]}` |
| `POST datasources/{id}/approve-all-descriptions/` | Bulk-accepts every pending AI description (same definition as above) exactly as drafted, in one bulk `UPDATE` per model. Returns `{"tables": N, "columns": M}` |
| `PATCH columns/{id}/` | Manual edit, or accept `ai_description` into `description` the same way as the table endpoint |

### Relations and query configs

| Method & path | Purpose |
|---|---|
| `GET tables/{id}/relations/` | List relations touching a table |
| `POST tables/{id}/relations/validate-all/` | Bulk human sign-off — sets `is_validated=True` on every relation touching this table (either side), whatever its `relationship_role`; returns `{"updated": N}`. Re-saves every `DsTable` touched, so a table (and the table on the other side of each relation) can move from `draft` to `ready` |
| `GET projects/{id}/relations/` | Every relation of a project across its datasources (Relationships screen). Filters: `?datasource=`, `?validated=true\|false`, `?source=` |
| `POST relations/` | Manually define a relation |
| `PATCH relations/{id}/` | Manual edit / validate one relation |
| `POST relations/import/` | CSV bulk import |
| `GET, POST datasources/{id}/query-configs/` | `SqlQueryConfig` list/create |

### Data quality & integrity

| Method & path | Purpose |
|---|---|
| `GET projects/{id}/quality/` | Profiling-derived findings (`catalog/quality.py`: not profiled, empty tables, tables without primary key, mostly-null and constant columns) plus a `checks` summary of configured rules and orphan checks. The profiling-derived part reads the catalog only and never queries a source |
| `GET, POST projects/{id}/quality-rules/`, `GET, PATCH, DELETE quality-rules/{id}/` | `QualityRule` CRUD — create/edit/delete need `catalog: edit`. Detail in [`backend/BACKEND_FUNCTIONALITIES.md`](./backend/BACKEND_FUNCTIONALITIES.md) (Data Quality & Integrity) |
| `POST quality-rules/{id}/run/`, `POST datasources/{id}/quality-checks/run/` | Run one rule synchronously / queue every enabled rule + referential-integrity check of a datasource — `catalog: run` |
| `GET projects/{id}/quality-checks/` | Latest `QualityCheckResult` per rule and per relation (cross-datasource relations reported as not checkable) |

**Quality rules and orphan checks do query the source.** Unlike the profiling-derived findings, `catalog/quality_checks.py` runs one bounded COUNT query per check (plus, when the data-exposure policy allows reading values, one small sample query) through `run_read_only_query` — i.e. through `validate_read_only_select`, the connector's read-only session and its statement timeout. Identifiers come from the catalog and are quoted by the dialect's identifier preparer; user-supplied values are validated and rendered as escaped literals. The `regex` rule type exists on PostgreSQL only.

## 8. Celery tasks

| Task | Kind |
|---|---|
| `introspect_datasource(datasource_id, tables)` | Deterministic — §2. `tables` is the explicit `[schema_name, table_name]` list from the picker; chains `interpret_relations` per table |
| `profile_table(table_id)` | Deterministic — §3 |
| `narrate_datasource`, `narrate_table`, `narrate_table_columns`, `narrate_column` | Agent — [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1. Bulk endpoints aren't separate tasks — they select the qualifying tables and enqueue the per-table task once per table |
| `interpret_relations(table_id, force=False)` | Agent — [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §2, chained after `introspect_datasource`/CSV import, no standalone trigger |
| `run_quality_checks(datasource_id, triggered_by_id)` | Deterministic — every enabled `QualityRule`, then every same-datasource relation's orphan check, sequentially (`catalog/quality_checks.py`) |

---

## 9. Frontend — Catalog Explorer (Schema Explorer)

`/orgs/[orgSlug]/projects/[projectId]/catalog` — a **tabbed canvas** (opened tables and datasource dashboards become tabs) rather than the list+drawer pattern used by simpler screens. Source: `app/(app)/orgs/[orgSlug]/projects/[projectId]/catalog/`.

### 9.1 Data fetching

Most screens fetch through Server Actions that wrap `apiFetch` (BFF pattern — the JWT never reaches the browser). A tabbed canvas must fetch a table's data **without a page navigation**, while sibling tabs stay mounted with their own data.

- Open tabs are client state in a Zustand store (`stores/catalog-tabs.ts` — `openTabs: CatalogTab[]`, `activeTab`, where a tab is `{kind: "table", id}` or `{kind: "dashboard", id, name}`).
- Each tab's *data* is fetched with **TanStack Query** (`hooks/useCatalog.ts`), whose `queryFn` is a Server Action (`lib/actions/catalog.ts`, `"use server"`) wrapping `apiFetch`. The Server Action still runs server-side (cookies, JWT, `BACKEND_INTERNAL_URL` stay put); TanStack Query adds caching/loading/refetch semantics.
- No public browser-callable API route is added and the access token is never shipped to the browser.

### 9.2 Screens

- **Tree** (secondary sidebar): datasource → schema → table, search-filterable, readiness `StatusPill` per table. Each datasource row has a **▸/▾ disclosure toggle** (browse its tables inline) separate from clicking the datasource **name**, which opens/focuses its **Datasource Dashboard tab**. Clicking a table name opens/focuses that table's tab. Each datasource row has an **Introspect** button opening the picker dialog (§2).
- **Datasource Dashboard tab** (`GET .../dashboard/`): stat tiles — schemas and tables in source (from a live `schema-preview` read, best-effort: if the connection is unreachable an inline note explains it and the other tiles still render), introspected tables, profiled / not-yet-profiled tables, empty tables (`row_count == 0`), tables and columns described by AI, total columns, 100%-null columns (`fully_null_column_count`, computed in SQL as one annotated `COUNT(*)` comparing each column's `null_count` with its table's `row_count`), and relations detected/acknowledged/pending.
  - **Profiling**: "Run profiling for all tables" / "Run profiling for non-profiled tables" (`profile-all` with `scope: "all" | "unprofiled"`), then the tab polls its dashboard query for a while so the tiles reflect completion. A destructive **"Delete tables with few rows…"** button opens a dialog where the user sets `max_rows` (default 0), sees a live count via `small-tables-count`, and confirms before `delete-small-tables` runs.
  - **AI Documentation**: "Describe all tables" and "Describe all tables' columns", with a "Redescribe everything" checkbox that sends `force: true`; "Pending AI Descriptions (N)" and "Approve all AI descriptions", both shown only when there are pending drafts.
  - A documentation panel lists the datasource's attached knowledge documents ([`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md)).
- **Table detail tab**: header (schema.table, row count or "Not profiled yet", API endpoint origin and sample basis for API tables) and three sub-tabs:
  - **Overview** — `grain` (placeholder "One row per…"), `business_entity`, `table_role`, `freshness`, description with an AI suggestion panel (accept / "Describe table again"), buttons "Save changes", "Run profiling", "Describe all columns", "Pending AI Descriptions (N)" for this table (computed client-side from the loaded table), and the readiness checklist.
  - **Columns** — sortable table (name with 🔑 for primary keys, type, description, profiling) with a compact null-share bar per row (red share = null %) so data-quality problems are visible at a glance.
  - **Relations** — relations touching the table, manual "add relation", per-relation validate and "validate all".
- **Column drawer**: four stat tiles — **Null count** (% subtext), **Distinct count** (% subtext), **Min**, **Max** — and, when `distinct_values` is present, a chip list of those values (the same data `value_domain` is seeded from). Below: the description textarea with the AI suggestion panel ("Describe column").
- **Pending AI Descriptions dialog**: table name (and column name), an editable textarea pre-filled with the AI draft, Accept / Regenerate per item. Editing before accepting sets `description_source=manual` instead of `generated`.
- **Query configs** — `/catalog/query-configs`, a sortable list per datasource with a create dialog.

### 9.3 Progress of async work

Introspection, profiling and narration are Celery tasks returning `queued`. The screen that triggered them polls its own queries for a short window (the tree while introspection runs, the table tab after "Run profiling"/"Describe…", the dashboard after bulk actions), so readiness pills and stat tiles update as each table's task lands.

---

## 10. Testing

- **Profiling correctness has a real integration test** (`test_profiling_computes_exact_stats` in `apps/catalog/tests.py`): a small table with known content is created on the test database (a real PostgreSQL instance) and the profiling task must return the *exact* expected `null_count`/`distinct_count`/`min`/`max` — off-by-one and dialect-quoting bugs in aggregate SQL are what mocks don't catch.
- Introspection idempotency: running `introspect_datasource` twice with a manually-set `description`/`grain` in between leaves those semantic fields unchanged.
- Readiness, permissions, endpoint shapes — plain `APITestCase`.
- Agent tasks (Schema Narrator, Relationship Interpreter) — mocked `llm` client.
- Bulk-trigger selection logic is tested independently of the LLM (task `delay` mocked): with `force=false` only tables without an `ai_description` are queued; with `force=true`, all of them.
- Profiling overview endpoint: `tests_profiling.py`. Quality rules and orphan checks: `test_quality_checks.py`.
