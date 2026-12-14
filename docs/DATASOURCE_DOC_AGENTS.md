# Datasource Documentation — AI Agents

> Operationalizes [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) into concrete agents: what each one reads, writes, and is prevented from getting away with. All agents run behind the `llm` app's common client ([`ARCHITECTURE.md`](./ARCHITECTURE.md) — provider-agnostic over Claude/OpenAI/Azure OpenAI via each project's `LLMProviderConfig`, see [`AZURE_OPENAI.md`](./AZURE_OPENAI.md)), mostly as Celery tasks ([`backend/BACKEND_ARCHITECTURE.md`](./backend/BACKEND_ARCHITECTURE.md)).
>
> Six agents, one pipeline: **Schema Narrator → Relationship Interpreter → Document Analyst → KPI Extractor → Lineage Mapper → SQL Dev Agent.** The first three document a datasource (the Document Analyst from the client's own documentation); `KPI Extractor`/`Lineage Mapper` tie business rules to real columns; the SQL Dev Agent helps explore the source with dialect-native SQL. Implementation detail lives in [`CATALOG_APP.md`](./CATALOG_APP.md) §4/§7, [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md), [`KPI_PROCESSING.md`](./KPI_PROCESSING.md) and [`SQL_DEV.md`](./SQL_DEV.md). None of them writes to, or reads from, anything but the project's own catalog, documents and source connections — and the only one that runs a query against a source (SQL Dev preview) does so read-only, through the connector guardrails.

| Agent | App | Reads | Writes |
|---|---|---|---|
| [Schema Narrator](#1-schema-narrator) | `catalog` | `DsTable`, `DsColumn`, `profiling_stats`, sample rows (policy permitting) | `ai_description` (datasource, table, column), `grain`, `business_entity`, `table_role`, `freshness`, `value_domain` |
| [Relationship Interpreter](#2-relationship-interpreter) | `catalog` | `TableRelation`, both sides' `DsColumn`/`DsTable` | `relationship_role`, `confidence` |
| [KPI Extractor](#3-kpi-extractor) | `kpis` | `DocResource.extracted_text` | `ProjectKpi` (draft rows) |
| [Lineage Mapper](#4-lineage-mapper) | `kpis` ↔ `catalog` | `ProjectKpi`, documented `DsColumn`s | `KpiMetricLineage` (suggested rows) |
| [Document Analyst](#5-document-analyst) | `knowledge` | `DocSection.text`, the datasource's real table list | `DocInsight` (draft rows, FK-resolved in Python) |
| [SQL Dev Agent](#6-sql-dev-agent) | `sqldev` | Source `DataSource`'s catalog (`relevant_tables`' `DsTable`/`DsColumn`), client documentation insights, chat history (`QueryExecMessage`) | `QueryExec.source_sql`, `QueryExec.relevant_tables` (suggestion) |

Every agent follows the same non-negotiable rule: **draft, never decide.** Nothing an agent writes is treated as authoritative until a human accepts it (`description_source`/`status` fields carry this distinction throughout the models — agents only ever write the `generated`/`draft` state).

**Client documentation as an input.** The **Document Analyst** (`apps.knowledge`, [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md)) turns documentation *the client provides about their own database* (PDF, Word, Excel, URL, image) into typed, catalog-anchored `DocInsight` rows. Every other agent reads the insights relevant to what it's working on, through one shared helper (`knowledge/context.py::insights_block`) that owns the character budget, the ordering, the deduplication and the `UNVERIFIED` labelling of unreviewed insights.

Attaching a document improves the *quality of the proposals*; it does not change the *rules of decision*: no agent writes anywhere additional, and the readiness gate is the same. On a datasource with no documentation the helper returns `""` and the prompts carry no documentation block (covered by a test). The injected block always carries one instruction: where client documentation contradicts the structural facts (types, keys, profiling, real rows), **the structural facts win, and the contradiction is to be surfaced rather than silently resolved** — client documentation is routinely years older than the schema it describes.

---

## Shared foundations

Before the per-agent detail, three things apply to all of them:

**1. Grounding, not invention.** An agent is only ever a passenger of the actual schema, never a source of it. Every prompt includes the *exact* rows the agent is allowed to talk about (real table/column names, real types, real FK pairs) pulled fresh from the database at task time — never from the LLM's training data or from a prior turn's memory. Where the model's output references an identifier, that identifier is validated against the real catalog before the suggestion is even shown to a human; anything that doesn't resolve is dropped, not silently kept.

**2. Structural guardrails do half the work.** Several of the model's FK constraints are, incidentally, hallucination guardrails: `KpiMetricLineage.ds_column` and `DocInsight.ds_table`/`ds_column` are real FKs to the catalog — an agent's suggestion *cannot* point at a column that doesn't exist; the database will reject it (and for the Document Analyst, the FK is resolved in Python after the model answers). Where a guardrail is structural rather than procedural, it's called out explicitly below instead of re-implemented as a prompt instruction (prompt instructions can be ignored; foreign keys can't).

**3. One retry pattern — with one named exception.** Every agent's output is presented as a suggestion next to the current value, with **Accept / Regenerate / Edit** (in the catalog, `AiDescriptionPanel`: accept the draft, or "Describe … again"). "Regenerate" re-runs the same task with the same inputs — agents are not conversational; there's no chat history to manage, which keeps prompts small and outputs reproducible. **The SQL Dev Agent (§6) is the one deliberate exception.** Writing a correct query is inherently iterative in a way a single classification or draft isn't — "no, join on `customer_id` not `customer_email`" is a real, common turn a single-shot Accept/Regenerate/Edit loop can't express well. So it alone keeps a real conversation (`QueryExecMessage`, [`SQL_DEV.md`](./SQL_DEV.md) §2), and its frontend surface is a genuine chat panel, not the diff-per-field pattern every other agent uses.

---

## 1. Schema Narrator

Implementation: `apps/catalog/narration.py` + `apps/llm/`.

**Purpose.** Draft descriptions at three scopes — datasource, table, column — plus `grain`/`business_entity`/`table_role`/`freshness` at the table level and `value_domain` at the column level. Column-level classification lives in the free-text `ai_description` itself (e.g. "This is the primary measure, summed for revenue reporting"), not in a separate structured field.

**Runs.** Six trigger granularities — table-level and column-level generation are independent (a column can be regenerated without touching its table's description, and vice versa), and a datasource gets its own summary. All six fan out to the same two underlying functions (`narrate_table`, `narrate_table_columns` — the latter takes an optional column-id filter, so "one column" and "all of a table's columns" are the same code path), never a different implementation per button:

| Trigger | Endpoint | Scope | Default behavior |
|---|---|---|---|
| "Describe datasource" (Datasource Dashboard tab) | `POST /api/v1/datasources/{id}/narrate/` | Datasource | Always runs; synthesizes from already-documented tables, not a fresh DB read. Errors if no tables introspected yet |
| "Describe all tables" (Datasource Dashboard tab) | `POST /api/v1/datasources/{id}/narrate-tables/` | Every table in datasource | Skips tables with non-empty `ai_description` unless `force: true` |
| "Describe table" (Table detail Overview) | `POST /api/v1/tables/{id}/narrate/` | One table | Always runs |
| "Describe all columns" (Table detail Overview) | `POST /api/v1/tables/{id}/narrate-columns/` | Every column of one table | Always runs — one LLM call for all columns of that table |
| "Describe column" (Column drawer) | `POST /api/v1/columns/{id}/narrate/` | One column | Always runs — same task as above with a single-column filter |
| "Describe all tables' columns" (Datasource Dashboard tab) | `POST /api/v1/datasources/{id}/narrate-columns/` | Every column of every table | Skips tables whose columns are all already described unless `force: true`; fans out one narrate-columns task per table |

Bulk levels require no new agent logic — the endpoint just decides *which* tables qualify, then enqueues one task per qualifying table (fan-out, per [Efficiency](#efficiency-note) below), identical to a human clicking "Describe" on each of them individually. Progress is a client-side poll of the relevant query (table detail, or the Datasource Dashboard's stat tiles) for a short window after triggering, not a bespoke progress bar — same pattern as introspection/profiling polling.

**Reads** (per table, one task per `DsTable`):
- `DsTable.schema_name`, `.table_name`, `.row_count`
- Every `DsColumn` on the table: `name`, `data_type`, `is_nullable`, `is_primary_key`, `ordinal_position`, `profiling_stats`
- Every `TableRelation` touching this table (to know what points where, before the Relationship Interpreter runs)
- Up to 5 sample rows (`SAMPLE_ROWS_IN_PROMPT`) from the rows stored by profiling — concrete values disambiguate what naming alone can't (e.g. a `status` column's actual values beat guessing from the column name)

> **This is the only agent of the six that puts a client's real values in a prompt** — every
> other one works from names, types, keys and counts. Whether it may is a per-datasource
> setting: `DataSource.llm_data_exposure` (`full` /
> `no_sample_rows` / `metadata_only`) decides, per connection, whether sample rows and observed
> values may leave. At `metadata_only` the platform stops *reading* them at all, and purges what it
> had stored. Enforcement is in `apps/catalog/data_exposure.py`, which filters the data structures
> rather than the finished prompt, so no prompt template can leak by omission. Full description of
> the flow, for a client security review: [`DATA_FLOW.md`](./DATA_FLOW.md) §2 and §4.

**Writes** (never sets `documentation_status = ready` by itself — readiness is computed, §5 of `DATASOURCE_DOCUMENTATION.md`):
- `DataSource.ai_description` (datasource scope)
- `DsTable.ai_description`, `.grain`, `.business_entity`, `.table_role`, `.freshness` (an unrecognised `table_role`/`freshness` value falls back to `unknown`)
- `DsColumn.ai_description`, `.value_domain`

`is_append_only` is not drafted by the agent; it is set by hand.

**Why `description` isn't written directly.** Every other field here is cheap to regenerate — an enum or a short phrase, no real authoring investment lost if "Regenerate" overwrites it. A description is prose a human may have spent real effort refining. So the agent never touches `description` itself: it writes `ai_description` (a standing "AI's current opinion," always current after a regenerate, never destructive), and a human *accepts* it into `description` (a normal `PATCH` copying the text across, setting `description_source = generated`) whenever they choose — possibly long after the table was last narrated, possibly never. Editing `ai_description`'s text before accepting sets `description_source = manual` instead, same as authoring one from scratch.

**Prompt context assembly.** The heuristics table in [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) §4.1 *is* part of the prompt (`_HEURISTICS`) — the agent is instructed to apply those naming/profiling patterns first, and to fall back to the sample rows when a column's purpose isn't clear from name + type + stats alone. Output is requested as structured JSON (one object per column plus one for the table), not prose, so it can be validated and diffed against current values before display.

**Keeping regenerated descriptions relevant, not repetitive.** The prompt always includes the *current* `ai_description` (when one exists) with an explicit instruction to reconsider rather than restate it — the model writes its second opinion with the first one in view, not blind. Structured calls use the shared client's default low temperature (0.2), so classification stays consistent across re-runs on unchanged data.

**Guardrails specific to this agent.**
- `value_domain` is only populated when `profiling_stats.distinct_count` is below a threshold (the agent is told the actual distinct count and instructed not to enumerate high-cardinality columns as if they were enums).
- `table_role`/`freshness` are validated against their choice lists server-side; anything else becomes `unknown`.
- `value_domain` is not written at a data-exposure level that withholds observed values — the prompt instructs `null`.
- Columns profiling has confirmed are 100% null are excluded from bulk column narration and receive a fixed placeholder description.
- `grain` is the one free-text field with no hard validation — and the one readiness check a human should confirm, precisely because it can't be checked mechanically.
- Since column-level classification lives inside `ai_description` prose rather than a validated enum, there's no structural guardrail catching a column mislabeled as a "measure" in the text — a deliberate trade-off (see [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) §3.2).

**Human-in-the-loop.** For descriptions, `ai_description` persists independently, so the "AI suggests: …" side is available to compare against and accept at any time, even if the table was narrated days ago and edited since — per table, per column, or in bulk through the Pending AI Descriptions dialog. The structured table fields (`grain`, `business_entity`, `table_role`, `freshness`) are written directly and edited in the table's Overview form.

**Failure modes & mitigations.**
| Failure | Mitigation |
|---|---|
| Misclassifies a numeric key (`customer_id`) as a measure | Each column is presented with its `primary_key` flag and the table's relations, and the heuristics tell the model to treat PK/FK columns as identifiers |
| Confidently wrong `grain` on an ambiguous table | The value is visible and editable in the Overview form; readiness also requires a business key and acknowledged relations |
| Drifts if re-run after the table's data has changed materially | Every run rebuilds the prompt from the current catalog (latest profiling stats and stored sample rows) — re-profile first to refresh them |
| Bulk run wastes calls re-drafting tables nobody's reviewed yet | Default (`force: false`) skips any table with a non-empty `ai_description`, not just `ready` ones — an unreviewed draft doesn't need a second draft |
| "Regenerate" on unchanged data just reproduces the same wording | The current `ai_description` is shown to the model with an instruction to reconsider rather than restate it |

<a id="efficiency-note"></a>*Efficiency note:* bulk mode runs one Celery task per table (fan-out), not one giant prompt for the whole datasource — keeps each prompt small/cheap, lets a human review-as-they-go instead of waiting for the whole schema, and means a partially-failed bulk run (one table's task errors) doesn't take the rest down with it.

---

## 2. Relationship Interpreter

Implementation: `apps/catalog/relationship_interpreter.py`; see [`CATALOG_APP.md`](./CATALOG_APP.md) §4 for idempotency, the hard confidence cap and exact trigger points.

**Purpose.** Classify what a detected `TableRelation` *means* — is this a fact pointing at a dimension, a dimension hierarchy (e.g. `product → category`), a plain lookup, or self-referencing (e.g. `employee.manager_id → employee.employee_id`)?

**Runs.** Automatically right after relation detection populates `TableRelation` rows (`source = generated`), so a human reviewing detected relationships (the table's Relations sub-tab, or the Relationships screen) already sees a proposed classification, not just a raw FK pair.

**Reads.** The `TableRelation` row itself (`from_column`, `to_column`, `relation_type`), plus both sides' `DsTable.table_role`/`business_entity` and `DsColumn.ai_description` *if the Schema Narrator has already run* — classification is more reliable once the Schema Narrator has run, because its classification is far more reliable once it knows which side is the transaction table and which is reference data.

**Writes.** `TableRelation.relationship_role` and `confidence`.

**Guardrails.**
- If `table_role` isn't documented yet on either side, the agent still runs — but `confidence` is hard-capped at 0.4 server-side (not just requested of the model in the prompt), so an undocumented pair can never come back reading as high-confidence. It degrades gracefully rather than blocking on ordering.
- `from_column`/`to_column` are never re-proposed by this agent, only classified — it cannot invent or redirect a relationship, only label one that structural detection already found.
- `is_validated` (existing field) is untouched by the agent — classification and validation stay separate; a human validates the *relationship's existence*, independently of whether they agree with its *classification*.

**Human-in-the-loop.** Inline on the relations table the FK detection populates — `relationship_role` is shown and editable next to the confidence/validated columns, with per-relation and "validate all" sign-off.

**Failure modes & mitigations.**
| Failure | Mitigation |
|---|---|
| Misreads a hierarchy (`dimension_hierarchy`) as a plain `fact_to_dimension` link | Low-stakes error — the join itself is unchanged; worst case is a slightly misleading label on a relation a human still validates |
| Self-referencing FK misclassified | Structural check first: if `from_column.ds_table_id == to_column.ds_table_id`, force `self_referencing` regardless of model output |

---

## 3. KPI Extractor

**Purpose.** Turn an uploaded business document (Word/PDF/Excel — `kpis.DocResource`) into structured `ProjectKpi` candidates (`apps/kpis/kpi_extractor.py`; see also [`KPI_PROCESSING.md`](./KPI_PROCESSING.md)).

**Runs.** On demand ("Extract KPIs with AI"), once text extraction (a separate, non-AI Celery task) has completed and `DocResource.extraction_status = done`.

**Reads.** `DocResource.extracted_text`, `KpiDomain` list (so the agent picks from real domains instead of inventing new ones), and a summary of the project's `ready` tables, so a KPI like "orders per region" can be extracted with an eye toward what's actually representable, not just what the document says in the abstract.

**Writes.** `ProjectKpi` rows: `name`, `description`, `formula` (still free text at this stage), `granularity`, `domain`, `status = draft`, `doc_resource` (traceability back to the source document — already a field on `ProjectKpi`).

**Guardrails.**
- `domain` must match an existing `KpiDomain.code`; the agent doesn't get to invent "Finance & Ops" if only "Finance" and "Operations" exist.
- Every extracted KPI keeps `doc_resource` set — traceability back to the source document.
- Formula is deliberately *not* forced into structured form at extraction time — that's the Lineage Mapper's job, once the KPI is confirmed relevant. Forcing structure too early, before a human has even agreed the KPI is worth tracking, would waste the harder reasoning step on KPIs that get rejected anyway.

**Human-in-the-loop.** Extracted KPIs land as `draft` in the KPI list ([`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §10.2) and are reviewed there before lineage is attached.

**Failure modes & mitigations.**
| Failure | Mitigation |
|---|---|
| Document is vague ("track sales performance") and yields an unusable KPI | Extraction errs toward *more, narrower* candidates rather than one broad one — narrow-and-wrong is a quick reject; broad-and-vague wastes a human's time figuring out what it even means |
| Same KPI extracted from two different documents | Candidates are compared with existing KPIs by (`name`, `domain`); a match is still inserted but flagged `duplicate_of`, shown as "Possible duplicate of …" in the KPI drawer for a human decision |

---

## 4. Lineage Mapper

**Purpose.** Bridge a confirmed KPI's free-text `formula`/`description` to actual `DsColumn`s — proposing `KpiMetricLineage` rows (§3.4 of `DATASOURCE_DOCUMENTATION.md`) instead of asking a human to hand-pick columns from scratch.

**Runs.** On request, when a human attaches lineage to a KPI (`GET /api/v1/kpis/{id}/lineage-suggestions/`, `kpis: run`). Synchronous — no Celery round-trip — in two passes: a table-relevance filter over the project's `ready` tables (likelihood ≥ 5, top 15), then column-level selection over the documented columns of the retained tables.

**Reads.** The `ProjectKpi.formula`/`.description`/`.granularity`, and the documented `DsColumn`s (non-empty `description`/`ai_description`) of `ready` tables, with their `profiling_stats`. There is no structured column role to pre-filter on, so the agent judges plausible numerator/denominator/filter/grouping candidates from description + statistics — see [`KPI_PROCESSING.md`](./KPI_PROCESSING.md) §6.

**Writes.** Nothing directly — it returns unsaved suggestions (`ds_column`, `role` = `numerator`/`denominator`/`filter`/`grouping`, `aggregation`); the human adds the ones they accept as `KpiMetricLineage` rows.

**Guardrails.**
- The "insufficient documented data" fallback below still applies if too few columns have any description at all to work from.
- If no candidate column set can plausibly satisfy the formula (e.g. the KPI needs data from a table that hasn't been documented, or doesn't exist in this project's datasources at all), the agent returns *no suggestion* with an explicit "insufficient documented data" reason — shown to the human as a blocker to resolve (usually: go document that table first), not swallowed as a silent empty result.

**Human-in-the-loop.** Suggestions are shown for acceptance; the human can still pick columns manually. A KPI reaches `validated` only once at least one `KpiMetricLineage` row exists ([`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) §3.4).

**Failure modes & mitigations.**
| Failure | Mitigation |
|---|---|
| KPI is genuinely computable from two different valid column sets (e.g. two revenue-like columns) | Both surfaced as ranked candidates, not a forced single answer |
| KPI requires a join path spanning three+ tables | Agent is allowed to return a multi-row lineage set (one `KpiMetricLineage` row per contributing column) — it's explicitly not restricted to a single column |

---

## 5. Document Analyst

Specified in full in [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md) §6 (`apps.knowledge`): turns sections of client-provided documentation into typed `DocInsight` drafts. Its guardrails are structural rather than prompt-based — a verbatim quote that can't be found in the source section drops the insight, the proposed table/column is resolved against the real catalog **in Python** after the model answers (ambiguous names stay unresolved), and an unresolved target caps the confidence server-side. Like every other agent here it only drafts: a human accepts, edits or rejects each insight.

---

## 6. SQL Dev Agent

**Purpose.** Help a human write and prove a correct query, in the source datasource's own SQL dialect, against the source itself (full spec: [`SQL_DEV.md`](./SQL_DEV.md)). There is no translation to another dialect and nothing is deployed: a final query is an exploration and lineage artefact.

**Runs.** Two entry points, both synchronous (not Celery — see [`SQL_DEV.md`](./SQL_DEV.md) §4):
1. **Suggest relevant tables** — a first-pass relevance filter over the datasource's tables (threshold 5, top 15 — same shape as the Lineage Mapper's table filter), run implicitly on a worksheet's first chat turn or explicitly via `suggest-tables`.
2. **Chat turn** — drafts or refines `source_sql` from the prompt and the conversation.

**Reads (chat turn).** The connector's dialect (a stated fact — see guardrails); the documented `DsTable`/`DsColumn`s of the worksheet's `relevant_tables` (grounding, per Shared foundations #1); the client-documentation insights for those tables; the full `QueryExecMessage` history; the current `source_sql`; and, if the last preview failed, the real `execution_log` error — the agent reacts to an actual database error, not a guess.

**Writes.** `QueryExec.source_sql`, appends a `user` + `assistant` `QueryExecMessage`, `status: draft → generated` (or stays `generated`); `relevant_tables` when it seeds them.

**Guardrails.**
- **Dialect is a prompt fact, never an inference** — the agent is told, explicitly, "the source is PostgreSQL" or "SQL Server" (or DuckDB over a flattened API), never asked to guess from column names, exactly the failure mode called out in [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) §6.
- **Identifier validation, adapted for a conversational tool.** Every FROM/JOIN target is checked against the real catalog (`identifiers.find_unknown_table_references`). Unlike every other agent here (which drops a hallucinated identifier before showing anything to a human), a chat turn surfaces an unresolved table as an inline warning on the assistant's reply and still shows the SQL — rewriting SQL a human is actively iterating on would be worse than a visible warning, and a truly bad identifier surfaces immediately the moment "Preview" runs against real data.
- **Never trusted un-run.** "Mark as final" is rejected unless the current `source_sql` matches what the last *successful* preview ran against `datasource`.
- **Preview execution is read-only and bounded**, not a guardrail on the agent's output but on what it's allowed to run: single `SELECT`/CTE statement only, hard 1000-row cap enforced server-side regardless of the query's own `LIMIT`, statement timeout, read-only session on PostgreSQL — see [`SQL_DEV.md`](./SQL_DEV.md) §4.
- Editing `source_sql` after `final` (chat or manual) silently reverts `status` to `generated` — a query that's actively being changed can't keep claiming to be finalized.

**Human-in-the-loop.** The SQL Intelligence worksheet ([`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §9): an editable "Source SQL" editor alongside a chat panel. "Preview" runs against the real `DataSource` and shows up to 1000 real rows; "Mark as final" is the explicit human action that closes the loop. The tables a query reads are shown from its SQL ([`SQL_DEV.md`](./SQL_DEV.md) §7).

**Failure modes & mitigations.**
| Failure | Mitigation |
|---|---|
| Wrong dialect function used despite explicit instruction | Fails loudly at "Preview" against the real source, before the query can ever reach `final` |
| Query is syntactically valid but semantically wrong (bad join, wrong grain) | This is exactly what preview-against-real-data exists to catch, cheaply and interactively — a human sees wrong rows immediately and says so in chat |
| Preview execution against `datasource` times out or errors | Surfaced verbatim in `execution_log`; `status` moves to `failed`, cleared back to `generated` by the next successful preview — never silently advances to `final` |

---

## Pipeline

```
introspect ──▶ profile ──▶ Schema Narrator ──▶ Relationship Interpreter
                                  │                     │
     client documents ──▶ Document Analyst (insights feed every agent's prompt)
                                  │                     │
                                  ▼                     ▼
                         (human confirms grain/roles, relationships, insights)
                                  │
                    documentation_status = ready (per table)

   DocResource ──▶ KPI Extractor ──▶ (human confirms KPI) ──▶ Lineage Mapper ──▶ (human confirms lineage)
                                                                       │
                                                          KPI status = validated
                                                          (KPI → columns lineage)

   SQL Dev Agent — chat loop, source dialect
      (draft ⇄ chat-refine ⇄ read-only preview against the source DataSource, ≤ 1000 rows)
                                  │
                      (human clicks "Mark as final")
                                  │
                                  ▼
                  query → tables lineage (sql_lineage, no LLM)
```

Only two kinds of edge are automatic: the Relationship Interpreter firing right after introspection's relation detection, and the Document Analyst chaining after a document's ingestion. Profiling and the Schema Narrator are started by a human (per table or in bulk); every other arrow is a human clicking "generate," "accept," "preview" or "mark final." The pipeline is agent-assisted at every step, agent-*decided* at none.

---

## Related docs

[`CATALOG_APP.md`](./CATALOG_APP.md), [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md), [`KPI_PROCESSING.md`](./KPI_PROCESSING.md) and [`SQL_DEV.md`](./SQL_DEV.md) hold the implementation detail of each agent's app. `sqldev` has no Celery tasks (chat and preview are synchronous), unlike the other agents — the reasoning is in [`SQL_DEV.md`](./SQL_DEV.md) §4.
