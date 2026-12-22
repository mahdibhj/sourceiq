# SQL Intelligence (SQL Dev)

> Companion to [`ARCHITECTURE.md`](./ARCHITECTURE.md) (data model) and [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §6 (the SQL Dev Agent). Backend home: `apps/sqldev` (authorization module `sqldev`). Frontend: `/orgs/[orgSlug]/projects/[projectId]/sqldev` ([`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §9).
>
> **Scope.** SQL Intelligence is how SourceIQ lets a human *explore* a source with SQL: a query is drafted and refined in the **source datasource's own dialect**, proven against the source itself with a read-only, capped preview, then marked final. It targets no platform — there is no conversion to another dialect and nothing is deployed anywhere. A final query is also a **lineage** artefact: the catalogued tables it reads are derived from its SQL (§7).
>
> **API datasources.** An API has no SQL dialect of its own. For a REST or OData datasource, the "native dialect" is **DuckDB**, run over the API's real records flattened into tables — the closest honest reading of "the dialect the data actually lives in" ([`API_DATASOURCES.md`](./API_DATASOURCES.md)). The dialect comes from the datasource's connector (`get_connector(ds).dialect`) rather than `db_type`: PostgreSQL/MSSQL for SQL sources, `duckdb` / "DuckDB (flattened API data)" for an API. The chat prompt states how the tables were built (child tables joined on `_parent_row_key = _row_key`, `json` columns to avoid, standard SQL preferred to DuckDB-only syntax), and a preview runs on a sample of the API's records — see §4.

---

## 1. Why dialect-native, against the source

Every other agent in this pipeline drafts a proposal a human reviews once (Accept/Edit/Reject). Writing a correct query is different — it's inherently iterative, and the fastest way to find out a `JOIN` or a `WHERE` clause is wrong is to run it against real data and look at real rows, in the dialect the data actually lives in (PostgreSQL, SQL Server, DuckDB over an API).

```
DEVELOP (this datasource's own dialect)
┌──────────────────────────────────────┐
│ prompt ──▶ AI drafts source_sql      │
│            │                         │
│            ▼                         │
│  chat: human ◀──▶ AI refines SQL     │
│            │                         │
│            ▼                         │
│  "Preview" — run against the real    │
│  DataSource, read-only, ≤ 1000 rows  │
│            │                         │
│            ▼ (repeat until happy)    │
│  human clicks "Mark as final"        │──▶ lineage: tables the query reads (§7)
└──────────────────────────────────────┘
```

Preview execution happens directly against the project's own `DataSource` connection (the credentials already used for introspection/profiling/connection-testing), through the same read-only guardrails as every other read SourceIQ makes (§4).

---

## 2. Data model

**`QueryExec`** (a worksheet):

| Field | Type | Notes |
|---|---|---|
| `project` | FK → `Project` | |
| `datasource` | FK → `DataSource` | The source connection this query is developed and previewed against; its connector fixes the SQL dialect for the whole worksheet |
| `relevant_tables` | M2M → `catalog.DsTable`, blank | The curated subset of `datasource`'s tables the chat prompt's catalog summary is built from — see §3.1 |
| `table_seq` | PositiveInt, not editable | The worksheet's number within its `(project, datasource)` — see §17 |
| `llm_provider` | Choice: `claude` / `chatgpt` / `azure_openai`, blank | |
| `prompt` | Text, blank | The natural-language request that started the worksheet |
| `source_sql` | Text, blank | SQL in `datasource`'s native dialect. Human-editable at any time |
| `status` | Choice: `draft` / `generated` / `final` / `failed` | See §5 |
| `preview_sample` | JSON, null | `{"columns": [...], "rows": [[...], ...], "row_count": N, "truncated": bool}` — last successful preview, capped at 1000 rows (§4) |
| `execution_log` | Text, blank | Error or timing detail from the last preview attempt |
| `executed_at` | DateTime, null | Timestamp of the last preview attempt (success or failure) |
| `last_previewed_sql` | Text, blank | Implementation detail of the finalize gate (§5) |
| `is_archived` / `archived_at` | Bool / DateTime, null | Soft-delete (§14) |
| `created_by` | FK → `auth.User`, null | |
| `created_at` / `updated_at` | | |

**`QueryExecMessage`** (the chat log):

| Field | Type | Notes |
|---|---|---|
| `query_exec` | FK → `QueryExec` | |
| `role` | Choice: `user` / `assistant` | |
| `content` | Text | The chat message shown in the panel |
| `created_at` | | Ordering is chronological, oldest first |

This is a deliberate, named exception to the rule stated in [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md)'s Shared foundations (#3 there): every other agent is single-shot, no conversation history. Writing SQL is inherently back-and-forth ("no, join on `customer_id` not `customer_email`"), so the SQL Dev Agent is the one agent in this pipeline that keeps a real conversation — see `DATASOURCE_DOC_AGENTS.md` §6.

**`SourceRoutine`** and **`RoutineScan`** (a source's views, stored procedures and functions, and the last scan that read them) are described with the feature, §18.

---

## 3. The chat loop — drafting and refining `source_sql`

**First turn.** Human picks a `datasource`, types a `prompt` and sends it (`POST /api/v1/query-execs/{id}/chat/`). The agent's context (`apps/sqldev/agent.py`, `chat_turn`):

- The connector's dialect label — stated as a prompt fact ("Datasource dialect: PostgreSQL"), never inferred from column names. For an API datasource, the facts about how its tables were flattened (see the header note).
- The documented tables and columns of `relevant_tables` (schema/table/column names, types, descriptions) — grounding, not invention, same "Shared foundations" rule #1 as every other agent (`DATASOURCE_DOC_AGENTS.md`).
- The client's own documentation for those tables (`agent.documented_rules` / `client_documentation`, fed by `apps.knowledge` — see "Related knowledge" below).
- The `prompt` text itself.

**Subsequent turns.** Human types a message in the chat panel (e.g. "also filter out cancelled orders," "that join is wrong, it should be on `region_id`"). The agent's context adds:

- The full `QueryExecMessage` history for this worksheet, oldest first.
- The current `source_sql` (edits build on what's there, not a blind regeneration).
- If the *last* preview failed: the real `execution_log` error text — the agent reacts to an actual database error, not a guess about what might be wrong.

Each turn: append a `user` `QueryExecMessage`, call the LLM (structured output: `{"sql": "...", "message": "...", "warnings": [...]}`), append the `assistant` message, overwrite `source_sql`, set `status = generated`. Logged to `LLMCallLog` like every other agent call (`task_name = "sqldev_chat"`, `scope_type = "query_exec"`).

**Identifier validation, adapted for a conversational tool.** Every FROM/JOIN target in the generated SQL (CTE names excluded) is checked against the tables introspected for `datasource` (`identifiers.find_unknown_table_references`, which shares its FROM/JOIN extraction with the lineage parser, §7). Every other agent in this pipeline *drops* an unresolved identifier outright before showing it to a human (`DATASOURCE_DOC_AGENTS.md` §"Shared foundations" #1) — here that would mean silently rewriting SQL the human is actively iterating on, which is worse than showing it. Instead, an unresolved reference is appended as a `warnings` entry on the assistant's chat message and the SQL is still shown, editable, and previewable. The check runs against every `DsTable` under `datasource`, not just `relevant_tables` (§3.1) — a typo'd or out-of-working-set table name is exactly what it exists to catch. It is table-level only (columns are not checked) and advisory: real execution against real data (§4) is the actual guardrail.

### 3.1 Relevant tables — narrowing the catalog summary before it's built

**Why.** Listing *every* `DsTable`/`DsColumn` under `datasource` on every turn would make the prompt grow with the catalog; on a large datasource that pushes a chat turn past the LLM provider's request size limit — the same bound the KPI Lineage Mapper needs ([`KPI_PROCESSING.md`](./KPI_PROCESSING.md) §6).

**How — the same two-pass shape as `kpis.lineage_mapper`'s table filter.** `QueryExec.relevant_tables` (§2) is a curated, per-worksheet subset of `datasource`'s tables; `agent._catalog_summary` builds the chat prompt only from this set. Two ways it gets populated:

1. **Implicit seeding.** The first time a worksheet's `chat_turn` runs with `relevant_tables` still empty, `suggest_relevant_tables` runs first: a lightweight first-pass LLM call rates every one of `datasource`'s tables' likelihood (0-100) of being relevant to `QueryExec.prompt`, using only table-level descriptions — not columns. Tables scoring ≥5 (`TABLE_RELEVANCE_THRESHOLD`) and ranking in the top 15 (`TABLE_TOP_N`) become the seeded `relevant_tables` — identical thresholds to the KPI Lineage Mapper's table filter (`task_name = "suggest_sqldev_relevant_tables"`).
2. **Explicit re-suggestion.** `POST /api/v1/query-execs/{id}/suggest-tables/` re-runs the same filter on demand, **overwriting** whatever is currently selected — a deliberate "start over with AI's best guess" action, not a merge, triggered from the worksheet's "Relevant tables" panel ([`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §9.3). `QueryExecSerializer` exposes both `relevant_tables` (writable id list) and `relevant_tables_detail` (read-only schema/table/readiness/description) so the panel needs no second round trip.

**Human-editable, not just AI-seeded.** Once seeded (either way), `relevant_tables` is freely editable via `PATCH /api/v1/query-execs/{id}/` — add a table the AI missed, remove one it included that isn't actually needed. Every *later* chat turn reuses whatever is currently in `relevant_tables` as-is; it is never silently re-filtered underneath a human's curation — only an empty `relevant_tables` triggers the implicit seeding path again. If the model needs a table that isn't in the working set, its chat reply is expected to say so (a prompt instruction, not an enforced guardrail) rather than inventing columns from a table it wasn't shown.

**What this doesn't change.** Identifier validation (above), preview/finalize (§4–§5) and lineage (§7) still read/check against every real `DsTable` under `datasource` — the curated set only scopes what the *chat drafting prompt* sees.

**Related knowledge, exposed alongside it.** `GET /api/v1/query-execs/{id}/related-knowledge/` (`QueryExecDetailViewSet.related_knowledge`) returns the `DocInsight`s this worksheet's next prompt will carry, serialized with the knowledge app's own `DocInsightSerializer`. It calls **`agent.documented_rules` itself** rather than re-deriving the selection: a second implementation would drift, and a rail that lists rules the prompt doesn't actually carry is worse than no rail. `Action.VIEW`, not `RUN` — it reads documentation and calls no provider. Because `documented_rules` scopes by `relevant_tables`, this list moves with the curation above. Shown in the worksheet's context rail ([`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §9.3), which is what makes "N documented rules applied" inspectable rather than a number to trust ([`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md) §10).

---

## 4. Preview execution — running against the real `DataSource`, safely

`POST /api/v1/query-execs/{id}/preview/` (`apps/sqldev/preview.py`) runs `source_sql` as-is against `datasource`'s live connection through its connector (`apps/datasources/connectors/`, the same package used for `test-connection`, introspection and profiling). **Synchronous**, not Celery — an interactive dev-loop action a human is actively waiting on: short-lived, bounded, and a Celery round-trip would make the loop feel broken.

Three things are enforced server-side, never left to the generated SQL's own good behavior (`Connector.run_read_only_query`, so no connector can skip them):

1. **Single read-only statement.** The submitted SQL must be exactly one `SELECT` (optionally preceded by `WITH` CTEs), checked before it ever reaches the connection (`validate_read_only_select`, `apps/datasources/connectors/readonly.py`) — these are live client databases, not sandboxes, and a preview must never be able to write to one. The check works in layers:
   - **Re-lexed with the target database's quoting rules** (`_neutralize`). Every string literal, quoted identifier and comment is replaced by a placeholder, lexed the way the *database* reads it, not the way sqlparse does: PostgreSQL's `standard_conforming_strings`, `E'…'` escapes and `$tag$` dollar quoting; SQL Server's `[…]` identifiers; nested block comments on both. What can't be lexed unambiguously is refused — an unterminated quote or comment, a backslash before a quote in a plain PostgreSQL string, an invisible control or space character. With an unknown dialect, the query must pass under both rule sets.
   - **One statement.** Any `;` left in the neutralized text, other than trailing ones, is refused; so is anything sqlparse splits into more than one statement. The first word must be `SELECT` or `WITH`.
   - **No DDL/DML anywhere** (`INSERT`, `UPDATE`, `DELETE`, `MERGE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `GRANT`, `REVOKE`, `EXEC`, `CALL`, `SELECT … INTO`…).
   - **Function denylist.** Names that reach outside the query are refused on every dialect: other connections and servers (`dblink*`, `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`, `sp_executesql`, `xp_*`), files (`pg_read_file`, `pg_ls_dir`, `lo_import`/`lo_export`…), sessions and configuration (`pg_terminate_backend`, `set_config`, `pg_reload_conf`…), sequences (`nextval`, `setval`) and query-from-a-string (`query_to_xml`…).
   - **SQL Server statement words.** T-SQL needs no `;` between statements, so `SELECT 1 EXEC('…')` is a batch of two. On SQL Server the words that start a statement with a side effect are refused anywhere in the query: `EXEC`, `EXECUTE`, `DECLARE`, `BEGIN`, `WAITFOR`, `BACKUP`, `RESTORE`, `DBCC`, `KILL`, `SHUTDOWN`, `RECONFIGURE`, `BULK`, `DENY`… All are reserved in T-SQL, so no unquoted column can carry those names.
2. **Hard 1000-row cap**, enforced by the app, not trusted to a `LIMIT`/`TOP` clause. The cursor is read for up to 1001 rows; if the 1001st exists, the response is truncated to 1000 and `preview_sample.truncated = true`.
3. **Statement timeout** (30s default) at the connection level, so a runaway query can't hang or load the source system.

**Second line of defence at the connection** (`apps/datasources/connectors/sql.py`). On PostgreSQL, the connection is put into a real read-only session (`psycopg2`'s `set_session(readonly=True)`) and given a `statement_timeout` before the query runs. SQL Server has no read-only session: the query runs in a non-autocommit transaction that is **always rolled back**, so a write that got past the validator is undone rather than committed, and `pymssql`'s query timeout bounds it. Neither is a guarantee — a sequence increment, an advisory lock or a heavy query until the timeout survives both ([`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) S-37). Stated plainly: `apps/sqldev` doesn't control what permissions the stored `DataSource` credentials actually have — a `DataSource` connected with a login that can only read (`SELECT` / `db_datareader`) is the real guarantee, and the recommended setup ([`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md) §3.6).

**API datasources.** For a REST/OData datasource the same endpoint runs `source_sql` in an ephemeral, locked-down in-memory DuckDB over records fetched for the occasion — the same single-SELECT guardrail, row cap and time budget (shared between the HTTP fetch and the query), plus DuckDB-specific refusals (`ATTACH`, `COPY`, `INSTALL`…) and a sandbox that can't reach a file, URL or extension ([`API_DATASOURCES.md`](./API_DATASOURCES.md)). The query runs on **a sample** (up to 10 000 records per endpoint), so a filter or aggregate covers the sample, not the whole API. `preview_sample.source_sample` says, per table, how many records were read and whether that was all of them.

On success: `preview_sample` set, `execution_log` cleared, `executed_at` updated, `status` becomes `generated` if it wasn't already `final`. On failure: `execution_log` holds the real database error, `status = failed`, `preview_sample` untouched (a stale-but-valid prior preview isn't destroyed by a subsequent bad attempt).

---

## 5. Status state machine

```
draft ──(first chat turn)──▶ generated ──(≥1 clean preview + "Mark as final")──▶ final
                                 ▲                                                 │
                                 └─────────── edit source_sql (chat or manual) ────┘
                                 ▲
                                 │
                         preview fails ──▶ failed ── (fix + re-preview) ──▶ generated
```

- **`draft`** — worksheet created, no `source_sql` yet.
- **`generated`** — `source_sql` exists (AI or manually written/edited), freely previewable and editable.
- **`final`** — a human has explicitly marked the query done. Gated: `POST /api/v1/query-execs/{id}/finalize/` is rejected (`code: not_previewed`) unless the status is `generated`, the last preview succeeded, and the *current* `source_sql` equals `last_previewed_sql` (no unpreviewed edits sitting on top) — "never trusted un-run". The serializer exposes the same check as `can_finalize`.
- **`failed`** — informational, not a dead end. Set whenever a preview attempt errors; cleared back to `generated` by the next successful preview. Does not block editing or re-generating.
- **Editing after `final`** (a new chat turn, or a direct manual edit to `source_sql`) silently reverts `status` to `generated` (`QueryExec.save()`) — a previously-clean preview no longer describes the current query.

Only `final`, non-archived worksheets count as deliverables: the project dashboard's `final_query_count`, the project lineage (§7) and the documentation block `sql_queries` ([`DOCUMENTATION_MANAGEMENT.md`](./DOCUMENTATION_MANAGEMENT.md)) all read that set.

---

## 6. Manual authoring, not just AI-drafted

Same principle as every other app in this codebase (`description_source` throughout the models): a human can create a `QueryExec` and write `source_sql` entirely by hand, no `prompt`/chat turn required — the AI path is the fast path, not the only path. `PATCH /api/v1/query-execs/{id}/` accepts a direct `source_sql` edit, subject to the same "reverts `final` back to `generated`" rule in §5.

---

## 7. Lineage of a query — tables and columns

`apps/sqldev/sql_lineage.py` — deterministic, not a full SQL parser and never an LLM call:

- **`extract_table_refs(sql)`** returns the raw FROM/JOIN targets in order of first appearance, CTE names (`WITH x AS (…)`, `, y AS (…)`, including CTEs declared with a column list such as `WITH [cte](a, b) AS (…)`) and duplicates excluded. Quoting (`"…"`, `[…]`, `` `…` ``) is stripped for comparison.
- **`resolve_table_refs(sql, datasource)`** resolves each target against the tables introspected for that datasource and returns `{"tables": [(raw, DsTable)], "unresolved": [raw], "ambiguous": [raw]}`. Resolution is conservative: a schema-qualified reference matches only that schema's table; a bare name matches only when exactly one introspected table carries it, and a name present in several schemas is reported as **ambiguous** rather than guessed (the same rule `knowledge.resolution` applies to insight targets). It never raises — SQL the regex can't read simply yields nothing.

Two consumers besides the identifier warning of §3:

- **`GET /api/v1/query-execs/{id}/lineage/`** (`QueryExecDetailViewSet.lineage`, `view` verb) — the tables the worksheet's current `source_sql` reads: `{"tables": [{"id", "schema_name", "table_name", "reference"}], "unresolved": [...], "ambiguous": [...]}`. The SQL is parsed from what is stored, never executed. Shown in the worksheet's "Source tables read" panel, which links each table to the Catalog.
- **`GET /api/v1/projects/{id}/lineage/`** (`apps/projects/views.py`, `ProjectLineageView`, module `catalog`) — the project-wide Data Lineage: KPI → columns (`KpiMetricLineage`) plus, for every `final` non-archived worksheet, the tables it reads (named `"Query {table_seq}"`, grouped by datasource).

"Relevant tables" (§3.1) is what the agent is *shown*; lineage is what the query *actually touches*.

`resolve_references(refs, datasource=None, index=None)` is the same resolution over a list of raw references, against a prebuilt `catalog_index(datasource)` when many statements of one datasource are resolved in a row; `resolve_table_refs` is `resolve_references(extract_table_refs(sql), datasource)`. The views and stored procedures of a source have their own, static analysis (§18).

### 7.1 Column-level lineage

`apps/sqldev/column_lineage.py` — `column_lineage(sql, datasource=None, dialect_code=None, index=None, catalog=None)`, parsed with **sqlglot** (`requirements.txt`, pinned) in the datasource's own dialect (`postgresql` → `postgres`, `mssql` → `tsql`, `duckdb` for API datasources — `Connector.dialect.code`). Never executed, never an LLM call. For each output column of a single SELECT (or of a `CREATE VIEW … AS SELECT`), the catalogued source columns it is computed from:

- **Tables are pinned first, with §7's rules** (`ColumnCatalog.resolve`): schema-qualified → that schema only; bare → only when one catalogued table carries the name. CTE names and table functions are skipped. Only pinned tables reach sqlglot's schema, so its own name resolution never reaches further than the regex path would.
- Then sqlglot qualifies the statement (`qualify`, `*` **expanded against the catalog's `DsColumn`s**) and traces each projection (`sqlglot.lineage.to_node`) through **CTEs, subqueries, derived tables, UNIONs (both branches) and aliases**.
- **Never guessed.** A source column on an ambiguous table comes back `ambiguous`, on an unknown table `unresolved`; an unqualified column the parser cannot attach to one source is `ambiguous` when several catalogued tables of the query carry the name, `unresolved` otherwise; a column the catalog does not list on a known table is `unresolved`; a `*` over a table that is ambiguous, unknown or without catalogued columns is not expanded (output `*` / `alias.*`, plus a warning).
- **Parse failures are explicit**: `status: "failed"` with sqlglot's message (or "needs exactly one statement" / "covers SELECT statements and view definitions only"). The table-level lineage (regex, above) is unaffected — it is computed independently and keeps its contract.

Result: `{"status": "ok"|"partial"|"failed"|"empty", "error", "warnings", "columns": [{"output", "transformation": "direct"|"derived", "sources": [{"status": "resolved"|"unresolved"|"ambiguous", "reference", "table_id", "table", "column_id", "column"}]}]}`. `direct` = the column is carried through unchanged at every hop; `derived` = an expression computes it. A constant or `COUNT(*)` has no source. Output names keep the SQL's own spelling; resolved references use the catalog's.

Both lineage endpoints add it next to their existing keys via `lineage_keys`: **`columns`** (the list) and **`column_lineage`** (`{status, error, warnings}`) — on `GET /query-execs/{id}/lineage/` and on every entry of the project lineage's `queries` (one `ColumnCatalog` read per datasource). Views scanned from a source carry theirs too (§18).

---

## 8. Permissions

Module `sqldev` of the module × verb grid ([`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md)), via `HasModulePermission(Module.SQLDEV)` on both viewsets:

- `view` — list/retrieve worksheets, `related-knowledge`, `lineage`; list a datasource's routines and read one routine's definition (§18).
- `edit` — create, `PATCH` (SQL, prompt, relevant tables), `finalize`, `archive`/`unarchive`, `DELETE`.
- `run` — `chat`, `suggest-tables`, `preview` (`required_action_map`), and the routine scan (§18): the executions that cost money or touch the client's database.

---

## 9. Deliberate limits

- **No dialect conversion and no deployment.** A query stays in its source dialect; SourceIQ does not translate it for, or ship it to, any target platform.
- **No read-only session on SQL Server** — the query runs in a transaction that is always rolled back (§4), which undoes a stray write but not every side effect; use a `SELECT`-only login.
- **Table-level lineage is regex-based**; a reference the regex can't read is simply absent from it. Column-level lineage (§7.1) needs a statement sqlglot can parse — otherwise it says so. Procedure and function bodies are analysed at table level only (§18); dynamic SQL inside them is flagged, not resolved.
- **No query versioning/history beyond the chat log.** `QueryExecMessage` records the conversation, but there's no "revert `source_sql` to an earlier turn" affordance — a human rereads the chat and re-edits manually.

---

## 10. LLM call logging

Chat turns and relevant-table suggestions log to `LLMCallLog` with `scope_type = "query_exec"` and `scope_id` = the worksheet, so the AI Logs tab links back to it (`apps/llm/scope_resolver.py`).

---

## 11. Worked example

1. A project has a PostgreSQL `DataSource` with `sales.orders`/`sales.customers` documented.
2. Human opens SQL Intelligence, clicks "New query", picks the datasource and types: "customers with their region and signup date, and their order count." The worksheet is created as **Query 1** of that datasource.
3. The agent seeds `relevant_tables` (`sales.customers`, `sales.orders`), drafts a `SELECT … JOIN … GROUP BY`. `status = generated`.
4. Human clicks "Preview" — 214 real rows come back, no `truncated` flag. The signup date is in the wrong timezone; human types: "convert signup_date to UTC."
5. Agent updates `source_sql`; human previews again — correct now. Clicks "Mark as final." `status = final`.
6. The "Source tables read" panel lists `sales.customers` and `sales.orders`, each linking to the Catalog; the project's Data Lineage now shows Query 1 reading those two tables.

---

## 12. Code map

- `apps/sqldev/models.py` — `QueryExec`, `QueryExecMessage`, `SourceRoutine`, `RoutineScan`.
- `apps/sqldev/views.py`, `serializers.py`, `urls.py` — viewsets with the §8 permissions.
- `apps/sqldev/agent.py` — chat turn and relevant-table suggestion, both synchronous, both through `apps/llm/client.py`.
- `apps/sqldev/preview.py` — preview execution over the connector's guarded read-only runner (§4).
- `apps/sqldev/identifiers.py`, `sql_lineage.py`, `column_lineage.py` — identifier warnings and lineage (§3, §7).
- `apps/sqldev/routines.py`, `routine_analysis.py`, `tasks.py` — views, procedures and functions (§18).
- Frontend: `app/(app)/orgs/[orgSlug]/projects/[projectId]/sqldev/`, `stores/sqldev-tabs.ts`, `lib/sql/`, `lib/sqldev/`.

---

## 13. Implementation notes

- **`last_previewed_sql`** tracks exactly which `source_sql` the last successful preview ran against, so "finalize" can enforce "no unpreviewed edits sitting on top" (§5) without re-running anything.
- **Tests** (`apps/sqldev/tests.py`, plus read-only-guardrail tests in `apps/datasources/tests.py`) mock the LLM and DB execution layers.

---

## 14. Archiving — hiding a worksheet without deleting it

`QueryExecDetailViewSet` exposes a hard `DELETE` (chat history, `source_sql`, everything); archiving gets a worksheet out of the tree without destroying it — the same mechanism as KPIs ([`KPI_PROCESSING.md`](./KPI_PROCESSING.md) §13).

 `QueryExec.is_archived` (bool, default `False`) + `archived_at` (nullable timestamp) — a soft-delete, deliberately *not* folded into `Status` (§5): archiving is orthogonal to that workflow. A `final` worksheet can be archived without losing that history, and un-archiving restores it exactly as it was.

**What "hidden" means, concretely:**
- `GET /api/v1/projects/{id}/query-execs/` excludes archived rows by default; `?archived=true` returns *only* archived rows (the dedicated "Archived" view, [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §9.1) — never a mixed list.
- `GET`/`PATCH`/`DELETE /api/v1/query-execs/{id}/` and every worksheet action (chat, preview, finalize, suggest-tables, lineage, related-knowledge) 404 for an archived worksheet — the only two actions still reachable are `archive`/`unarchive` themselves (`QueryExecDetailViewSet.get_object`). Hard-deleting an archived worksheet requires un-archiving it first, a deliberate extra step against accidental data loss.
- The project lineage, the dashboard's `final_query_count` and the documentation's `sql_queries` block all exclude archived worksheets.

**Endpoints.** `POST /api/v1/query-execs/{id}/archive/` and `.../unarchive/` — each rejects (400, `code: already_archived`/`not_archived`) if the worksheet is already in the target state; `edit` verb, like every other write on this viewset.

**Not built:** a bulk archive/unarchive action, or auto-archiving worksheets abandoned in `draft`.

---

## 15. SQL Studio mode — an SSMS-inspired alternate view

**What it is.** A workspace-level toggle (`SqldevWorkspace`, top-right control, deliberately *not* persisted — every page load lands back in Normal mode) between "Normal" (chat + relevant-tables, unchanged) and "SQL Studio": an object-explorer tree on the left, a syntax-highlighted editor in the middle, results below — same worksheet tabs shared between both modes. **Studio mode has no query-creation flow of its own** — no "New Query" anywhere in it, by design. It's a different way to *edit* whatever `QueryExec` is already open (including a still-blank one), not a second path to create one; you still open or create a worksheet from Normal mode's tree/chat first.

**Full screen.** Studio mode takes over the whole viewport: while it's on, `SqldevWorkspace`'s root element switches to `fixed inset-0 z-40 bg-background`, which escapes the project layout's `p-6` `main`, **and the project sidebar is unmounted entirely** — `stores/app-chrome.ts` (`useAppChromeStore.sidebarHidden`), set by `SqldevWorkspace` in an effect and read by `ProjectSidebar`, which returns `null`. A store rather than a prop because the two ends straddle a server/client boundary: `ProjectSidebar` is rendered by the project's server-component layout, and there's no prop path from a client screen several routes deep. Unmounting, not just covering: a sidebar hidden behind an overlay still holds tab-focusable links and is still announced by screen readers. The effect's cleanup resets `sidebarHidden` to `false` on unmount — navigating away from SQL Dev without leaving Studio first would otherwise strand the app with no navigation (covered by `sqldev-workspace.test.tsx`). Implemented by re-classing *the same* element rather than portalling it to `document.body` — a portal changes the element type at that position in the React tree, so React would unmount and remount the whole subtree on every toggle and `QueryExecWorksheet`'s local `localSourceSql` (unsaved edits) would silently reset to the server values. `z-40` deliberately sits below the app's `z-50` overlay convention (`drawer.tsx`, `dialog.tsx`, `quick-preview-modal.tsx`) so Studio's own quick-preview modal still stacks above it; the object tree's right-click menu is a descendant, so it resolves inside Studio's stacking context. The top-right "✕ SQL Studio" button stays visible as the only exit — no Escape handler, since `quick-preview-modal.tsx` already binds Escape and one keypress must not both close the modal and drop out of Studio.

**Only reachable with a worksheet open.** The toggle is `disabled` while `activeId === null`, with a `title` explaining why — Studio edits an already-open worksheet, so with none open it would just be an empty full-screen shell. Its hover styling is suppressed rather than `pointer-events-none`, or the browser wouldn't show that `title`. The matching exit: closing the last tab from inside Studio flips the workspace back to Normal (the effect on `studioMode && activeId === null`), since the tree and "New query" only exist there — otherwise the user is stranded full-screen with nothing to edit.

**Resizable editor/results split.** Studio's editor pane is drag-resizable against the results pane below it. The worksheet becomes a two-pane flex column in Studio mode (`overflow-hidden` on the container, each pane scrolling itself) instead of Normal mode's single scrolling column, with a `role="separator"` handle between them — same one-remembered-size, clamped, `localStorage`-restored convention as the SQL Dev left panel and `components/ui/drawer.tsx`, just on the vertical axis (`sqldev-studio-editor-height`, default 340, min 120). The maximum is computed per drag from the pane's own measured height minus a 140px floor for the results area, so the "Run"/"Save" row can never be dragged out of reach; the measurement is taken once at `mousedown` rather than on every `mousemove`. Normal mode is untouched — no splitter, no fixed editor height.

**Object tree** (`studio-object-tree.tsx`) — scoped to the active worksheet's own datasource, not a multi-datasource picker: a query already only ever runs against the one datasource it was created for, so there's nothing to pick. Schema → table → column, same lazy-loading shape as `catalog-tree.tsx` (`useTables` for the schema/table list, `useTable` fetched only once a table row is expanded, for its columns). Double-clicking a table inserts its schema-qualified name at the cursor; double-clicking a column inserts just the column name — both via an imperative `insertAtCursor` handle on the editor (`StudioSqlEditorHandle`), not a controlled-value round-trip. Right-clicking a table offers "Select top 100 rows" (below).

**Editor** (`studio-sql-editor.tsx`) — CodeMirror 6 (`@uiw/react-codemirror` + `@codemirror/lang-sql`), the code-editor dependency of the frontend. The SQL dialect is matched to the query's own real `dialect_code` (`lib/sql/dialects.ts`) — `mssql`/`postgresql` get CodeMirror's matching built-in keyword/quoting rules, anything else falls back to a neutral `StandardSQL` dialect rather than guessing. `duckdb` (an API datasource's queries) maps to CodeMirror's `PostgreSQL` dialect and to sql-formatter's own `duckdb` grammar. `mysql` is mapped too even though **no MySQL connector exists** — the SQL connectors in `apps/datasources/connectors/` are `postgresql`/`mssql` only — so that branch is currently unreachable; it is not a claim of backend support. Theme (`lib/sql/codemirror-theme.ts`) is built entirely from CSS custom properties (`var(--foreground)`, `var(--sql-keyword)`, etc., `globals.css`) via `@uiw/codemirror-themes`' `createTheme`, so it re-colors with the app's own light/dark switch automatically — no JS-side theme reactivity needed, same reasoning as every other themed surface in this app. `Ctrl`/`Cmd`+`Enter` runs the query — the same `preview` action the "Run"/"Preview" button already triggers (Studio mode just relabels "Preview" to "Run ▶" and makes it `variant="primary"`; the underlying save-then-preview mutation, `QueryExecWorksheet`'s `handlePreview`, is untouched and shared with Normal mode).

**Format SQL** — a toolbar button next to the editor, `sql-formatter`'s `format()` with the same dialect mapping (`lib/sql/dialects.ts`'s `formatterLanguageFor`, `tsql`/`postgresql`/`duckdb`/`mysql`/generic `sql`), applied to local editor state only (still requires "Save edits" to persist, same as any other edit).

**Quick preview — "Select top 100 rows"** — a dedicated backend endpoint, **not** routed through `QueryExec` at all: `POST /api/v1/tables/{id}/quick-preview/` (`DsTableViewSet.quick_preview`, `apps/catalog/views.py`). Builds a dialect-correct `SELECT TOP 100 ...` (MSSQL) / `... LIMIT 100` (PostgreSQL) server-side from the table's own `schema_name`/`table_name` — never client-supplied SQL text — via the `build_select_top_n` helper in `apps/datasources/connectors/`, then runs it through the exact same `run_read_only_query` §4 already uses (same guardrails, same 1000-row cap machinery capped further to 100 here, same timeout). Nothing is persisted and no `QueryExec` is touched — a pure throwaway peek, shown in a dismissible modal (`quick-preview-modal.tsx`, reusing `ResultGrid` verbatim) closed via the `×` button, `Escape`, or a backdrop click, same convention as `components/ui/drawer.tsx`.

**Not built:** autocomplete/IntelliSense (CodeMirror's SQL package supports it; it isn't wired up), a MySQL connector (the dialect mapping is future-proofing), and multi-datasource browsing in the tree (out of scope — a query is always scoped to one datasource).

---

## 16. Open worksheets survive a refresh

**What it is.** Which worksheet tabs are open, and which one is active, are remembered across a page reload. Purely client-side — nothing about "open tabs" belongs on the server, since it's a per-browser view preference, not shared state.

**Where it lives.** `stores/sqldev-tabs.ts` writes to `localStorage` on every mutation (`openQueryExec`, `closeTab`, `setActiveId`), same write-through convention as the left-panel width and the sidebar collapse flag. The key is **per project** (`sqldev-open-tabs-<projectId>`): a `QueryExec` id only means anything inside its own project, so one key each beats a single shared key plus a mismatch branch, and each project keeps its own tabs.

**Two guards, both necessary.**

- *Restored ids are checked against the live worksheet list first.* `SqldevWorkspace` waits for `useQueryExecs(projectId)`, then calls `restoreSaved(projectId, liveIds)`, which keeps only ids still present (and drops the saved active id onto the first survivor if it's gone). Without this, a worksheet archived or deleted since the last visit would restore as a tab whose `useQueryExec` never resolves — `QueryExecWorksheet` renders "Loading…" indefinitely in that case, so it would look like a hang. `restoredFor` makes the restore fire once per project, so a refetch of that list can't re-open tabs the user has since closed, and a restore never clobbers a worksheet the user opened first (the `?openQueryExec=` deep link used by AI Logs' "Scope" links, or just a fast click on the tree).
- *The store is told which project it holds tabs for.* The tabs store is module-global while `projectId` is a route param, so `setProject(projectId)` clears the tabs on a project change — otherwise navigating from project A's SQL Dev to project B's would leave A's tabs open in B.

**Not persisted:** the workspace mode (Normal vs SQL Studio) — deliberate, per §15: a refresh lands back in Normal mode. Unsaved SQL edits are also not persisted; only which worksheets are open is.

---

## 17. "Query n" naming and a collapsible tree

### 17.1 Worksheets are numbered per datasource

**The rule.** A worksheet's number is `QueryExec.table_seq`, its position **within its `(project, datasource)`** — the same grouping the tree uses. The UI names it `Query {table_seq}` (`lib/sqldev/query-exec-name.ts`): `queryExecName` → `"Query 1"` for the tree rows, whose datasource group header directly above already says which datasource the number belongs to; `queryExecNameWithDatasource` → `"Query 1 - Sales DB"` for anything shown *outside* those groups — the tab bar and the flat Archived list — where a bare number has nothing to anchor it. The prompt moves to the tab's hover `title`, since it still says what the query is *for*. The backend (project lineage, Knowledge Graph, documentation) uses the same `"Query 1"`.

**Stored, not derived.** A number computed at render time from the row's position isn't a name: archive Query 2 and every query below it would silently rename itself. Stored means archiving leaves 1, 3 — a visible hole, which is the honest outcome.

**Assignment lives in `QueryExec.save()`**, not the serializer, so every path (API, admin, agent code, tests) numbers the same way:

- On create, `table_seq = max(seq for this project + datasource) + 1` (`next_table_seq`), counting **archived worksheets too** — otherwise unarchiving one could collide with a number handed out since.
- Assignment runs inside a transaction that takes a `select_for_update` lock on the worksheet's `Project` row, so two simultaneous creates can't read the same max and both claim it. The lock is per project and only taken on creation.
- The number is assigned once and never recomputed afterwards.
- The field is read-only in both serializers — `"table_seq": 99` in a request body is ignored, not honoured.

### 17.2 The tree's datasource groups expand and collapse

**Grouped by datasource id, not name.** Two datasources could share a name, and each has its own sequence — merging them by label would put two "Query 1"s in one group. Within a group, queries are sorted by `table_seq` (the tree is a table of contents) rather than the API's most-recently-updated-first.

**Collapse state is remembered per project** in `localStorage` (`sqldev-tree-expanded-<projectId>`), same convention as the panel widths and the open tabs (§16). The map stores *collapsed* keys, so a group that appears after the state was saved (a new datasource) defaults to expanded.

**Opening a query focuses its datasource:** clicking a query collapses every other group. Clicking a group header is a plain toggle that leaves the other groups alone.

**The active worksheet's row is highlighted** in the tree.

**Not built:** renaming a worksheet by hand (the number is the name), and reordering queries within a group.

### 17.3 The rail's header: three segments and a search box

**"+ New" is a third segment of the Active/Archived toggle**, not a full-width button under it. It's an *action*, not a view: it opens the New query dialog (datasource + prompt; the datasource is pre-selected when the project has only one) and never takes the selected styling. It's reachable from the **Archived** view too; creating from there switches the tree back to Active — otherwise the dialog would open a tab for a worksheet the visible list doesn't contain.

**The search box filters both views as you type**, client-side over the list already fetched. One substring test does the whole job: it matches `queryExecNameWithDatasource(item)` ("Query 2 - Sales DB"), which carries both names, so typing a datasource name keeps that datasource's whole group and typing a query name narrows within it.

**Groups force-expand while a search is active** (§17.2's collapse state is left untouched, just overridden), since a collapsed group would otherwise hide its own matches. An empty result says "No queries match …" rather than looking like a project with no queries.

### 17.4 No worksheet header

The worksheet has no header row above the SQL editor: the tab bar names the worksheet and its datasource (§17.1), the tree carries each worksheet's status pill, and the editor's own "Source SQL (MSSQL)" label carries the dialect. Archiving happens from the tree row's hover action (§14), which also **closes the worksheet's tab**.

**What stays where it was:** Preview/Run and Mark as final/Save, in the action row below the editor.

---

## 18. Views, stored procedures and functions

A source's own views and procedures are lineage too: a view reads tables, a procedure loads one table from others. SourceIQ reads their **definitions** and analyses them as text — **never executes them**.

**Reading.** `Connector.list_routines()` (`apps/datasources/connectors/base.py`) returns `{"routines": [{"schema_name", "name", "kind", "signature", "definition"}], "truncated"}`. It sends the connector's `routines_query()` through `run_read_only_query` — the same `validate_read_only_select` guardrail, with its own cap and timeout (`ROUTINES_ROW_CAP = 5000`, `ROUTINES_TIMEOUT_SECONDS = 60`). `supports_routines` says whether a connector can answer; the base `Connector` (API sources, unknown engines) cannot and raises `NotImplementedError`.

| Engine | Query |
|---|---|
| PostgreSQL | Views and materialised views from `pg_class` (relkind `v`/`m`) with `pg_get_viewdef(oid, true)` — what `pg_views` itself uses; functions and procedures from `pg_proc` (prokind `f`/`p`) with `pg_get_functiondef` and `pg_get_function_identity_arguments` (the `signature` that tells overloads apart). `pg_catalog`, `information_schema`, `pg_*` schemas, C/internal functions and objects owned by an extension are left out. The session is `readonly` as for any preview. |
| SQL Server | `sys.sql_modules` joined to `sys.objects`, types `V`, `P`, `FN`, `IF`, `TF`, `is_ms_shipped = 0`. `definition` is NULL for an encrypted module or without VIEW DEFINITION: stored empty, with a warning. |

**Analysing.** `apps/sqldev/routine_analysis.py` (`analyse_definition(definition, dialect)`), deterministic and regex-based like §7. Comments and string literals are blanked first (in PostgreSQL the dollar-quoted body is kept as code). Then:

- **writes**: targets of `INSERT [INTO]`, `UPDATE … SET`, `DELETE [FROM]`, `MERGE [INTO]`, `TRUNCATE [TABLE]`, `CREATE/ALTER/DROP TABLE`, and in T-SQL only `SELECT … INTO` / `OUTPUT … INTO` (in PL/pgSQL, `SELECT … INTO` assigns a variable). An UPDATE/DELETE alias is mapped to its table only when the same statement declares it;
- **reads**: `FROM`/`JOIN`/`USING` targets not followed by `(` (table functions, subqueries), CTE names, the DELETE target's own `FROM`, `EXTRACT(… FROM …)`-style functions, `IS DISTINCT FROM` and cursor `FETCH … FROM` excluded;
- **calls**: `EXEC proc` (T-SQL) and `CALL proc(…)` (PostgreSQL);
- **left out on purpose**: T-SQL `#temp` tables, `@table` variables and the trigger pseudo-tables `inserted`/`deleted`, and temporary tables the routine creates itself;
- **warnings**, never guesses: dynamic SQL (`EXEC(@sql)`, `sp_executesql`, PL/pgSQL `EXECUTE`), calls to other procedures, a missing definition.

**Storing.** `SourceRoutine` (datasource, schema_name, name, signature, kind `view`/`procedure`/`function`, definition, `tables_read`, `tables_written`, `calls`, `warnings`, `column_lineage` (views only, see below), fetched_at) keeps the **raw** references; they are resolved against the catalog when served (`sql_lineage.resolve_references`, same never-guess rules as §7), so a re-introspection shows without a re-scan. `RoutineScan` (one per datasource: status `queued`/`running`/`success`/`failed`, error, routine_count, truncated, requested_by/at, started/finished_at) records the last scan. A rescan keeps the ids of routines still present, updates them and deletes the ones gone; a failed scan leaves the previous routines untouched.

**Endpoints** (module `sqldev`):

- `POST /api/v1/datasources/{id}/routines/scan/` — `run`. Queues the Celery task `sqldev.tasks.scan_routines` (`routines.scan_datasource_routines`) and answers `202` with the scan state; `400 routines_unsupported` for an API datasource.
- `GET /api/v1/datasources/{id}/routines/` — `view`. `{"scan": {datasource_id, datasource, supported, status, error, routine_count, truncated, requested_at, finished_at}, "routines": [...]}`; each routine `{id, datasource_id, schema_name, name, signature, kind, table_id, reads, writes, calls, warnings, column_lineage, fetched_at}`, where `reads`/`writes` are `[{reference, status: resolved|unresolved|ambiguous, table_id, table}]` and `table_id` links a view to the catalogued table of the same name. No definitions in the list.
- `GET /api/v1/routines/{id}/` — `view`. One routine with `datasource` and its full `definition`.
- The project's Data Lineage (`GET /projects/{id}/lineage/`, §7) adds `routines` (every stored routine of the project's datasources, with `datasource`, no definition) and `routine_scans` (one scan state per datasource, `supported` false for API sources).

**Column lineage of views.** At scan time, each view's definition goes through `column_lineage` (§7.1) against the catalog of that moment and is stored on `SourceRoutine.column_lineage`; when served, each resolved source's ids are re-read by `schema.table` + column name (`routines.refresh_column_sources`), so a source column gone from the catalog turns `unresolved` rather than linking to a deleted row. A `*` expansion reflects the catalog at scan time — rescan after a re-introspection. Every routine payload carries `column_lineage` (`null` for procedures and functions).

**Not built:** column lineage of procedure and function bodies (they are sequences of statements; reads and writes stay table-level), resolution of dynamic SQL, and following calls transitively (a procedure that calls another lists the call, not the callee's tables).
