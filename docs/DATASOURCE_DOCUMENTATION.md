# Datasource Documentation — Vision & Process

> Companion to [`ARCHITECTURE.md`](./ARCHITECTURE.md)'s `catalog`, `knowledge`, `kpis` and `sqldev` apps (implementation detail: [`CATALOG_APP.md`](./CATALOG_APP.md), [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md), [`KPI_PROCESSING.md`](./KPI_PROCESSING.md), [`SQL_DEV.md`](./SQL_DEV.md)). It describes how a connected datasource is documented so that SourceIQ's downstream consumers succeed:
>
> 1. **SQL Intelligence** (`sqldev` app) can generate *correct* queries in the source's own dialect without guessing.
> 2. **Business rules & KPIs** (`kpis`) are traceable to the exact source columns that compute them (Data Lineage).
>
> SourceIQ does not target any platform: understanding the source is the deliverable.

---

## 1. Why documentation quality is the bottleneck

Schema introspection alone (`DsTable`/`DsColumn`) tells an LLM *what exists* — table names, column names, types, nullability, FK-shaped relationships. It does not tell it:

- What grain a table is at ("one row per what?") — get this wrong and every aggregate computed over it is silently mis-aggregated.
- Which numeric columns are additive measures vs. numeric-typed identifiers (a `customer_id` is numeric; it is not a measure).
- Which columns change over time in ways that matter for history (a customer's address) vs. are simply overwritten (a typo fix).
- Which specific columns a business KPI depends on.

None of this is recoverable from column names and types with full reliability — but a good deal of it is usually **written down somewhere the platform can read**: a data dictionary, a functional spec, a wiki page. That is what the documentary layer (§2) captures, and it is the cheapest fix of all: the client already did the work. An agent that has to guess will produce SQL that *runs* but is *wrong* — the most expensive kind of bug in analytics, because it looks correct until someone reconciles a reported number against the source system.

The goal is to close that gap with the **smallest possible amount of human effort**: the machine drafts everything it can safely infer, and a human confirms only the judgment calls that matter.

---

## 2. Five layers of documentation

| Layer | Captures | Populated by | Where |
|---|---|---|---|
| **Structural** | Tables, columns, types, keys, row counts, min/max/null/distinct stats | Automatic introspection + profiling (Celery) | `DsTable`, `DsColumn` |
| **Semantic** | Business meaning, grain, table role, value domains | AI-drafted from the structural layer + naming heuristics → human-validated | `DsTable`/`DsColumn` semantic fields (§3) |
| **Relational** | What a detected relationship *means* (not just that it exists) | AI-drafted from `TableRelation` + profiling → human-validated | `TableRelation.relationship_role` |
| **Metric lineage** | Which columns + aggregations compute each KPI | Authored when a KPI is defined/validated | `kpis.KpiMetricLineage` |
| **Documentary** | What the client's own documentation (PDF, Word, Excel, wiki page, ERD screenshot) states about the database — business rules, join rules, glossary, grain statements | Uploaded by a human → AI-extracted into typed `DocInsight` rows → human-reviewed | `apps.knowledge`, see [`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md) |

The structural, semantic, relational and documentary layers document the *datasource*. The metric-lineage layer documents the *bridge* between datasources and the business metrics people asked for — it turns "we know the tables" into "we know which columns compute this KPI."

---

## 3. Semantic fields

These fields live on the `catalog`/`kpis` models (canonical field list: [`ARCHITECTURE.md`](./ARCHITECTURE.md)). Descriptions follow the `description_source` pattern (`generated` / `manual` / `imported`) so provenance stays consistent: the UI always shows whether a human confirmed a value or the AI drafted it.

### 3.1 `DsTable`

| Field | Type | Purpose |
|---|---|---|
| `grain` | Text | "One row per ___." The single highest-leverage fact for writing correct aggregates. |
| `business_entity` | Char | Plain-language name of the real-world thing this table represents (e.g. "Customer order line item"). |
| `table_role` | Choice: `transaction` / `event_log` / `snapshot` / `reference` / `bridge` / `unknown` | Fact-vs-reference hint. |
| `freshness` | Choice: `real_time` / `hourly` / `daily` / `weekly` / `static` / `unknown` | Expected update cadence of the data. |
| `is_append_only` | Bool | Whether rows are ever updated/deleted in place. |
| `documentation_status` | Choice: `not_started` / `draft` / `ready` | Readiness gate — see §5. |

### 3.2 `DsColumn`

Column classification (business key, measure, date, status flag, …) is not a structured field: it lives in the free-text `description`/`ai_description` ("This is the primary measure, summed for revenue reporting"). Agents that need it — the Lineage Mapper, the SQL Dev Agent — read it from that text together with `profiling_stats`, the same way a human reading the catalog would. The trade-off: less structure to maintain and validate, but classification is not a queryable, enum-constrained fact.

| Field | Type | Purpose |
|---|---|---|
| `value_domain` | JSON, null | Enumerated valid values or a numeric/date range. Populated from the distinct values seen while profiling when `distinct_count` is low. |

`description`/`description_source` must be *business*-oriented ("total amount the customer was charged, after discounts"), not *technical* ("numeric(10,2), nullable"). Alongside them, `ai_description` holds the AI's current draft, kept separate from `description` so accepting/regenerating it never overwrites a human's own wording — see [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §1.

### 3.3 `TableRelation`

| Field | Type | Purpose |
|---|---|---|
| `relationship_role` | Choice: `fact_to_dimension` / `dimension_hierarchy` / `lookup` / `self_referencing` / `unknown` | What the FK-shaped relationship actually *means* (the values use a dimensional vocabulary, but they classify source relationships). |

### 3.4 Metric lineage (`kpis`)

A KPI with a free-text `formula` (`ProjectKpi`) is not machine-checkable, so a linking model ties it to real columns:

```
KpiMetricLineage
├── kpi            FK → kpis.ProjectKpi
├── ds_column      FK → catalog.DsColumn
├── role           Choice: numerator / denominator / filter / grouping
└── aggregation    Choice: sum / avg / count / count_distinct / min / max / none
```

This makes "does every validated KPI compute against real, documented columns?" a query instead of a hope.

---

## 4. The documentation workflow

1. **Introspect** (automatic) — populate `DsTable`/`DsColumn`/`TableRelation` structurally.
2. **Profile** (automatic) — populate `row_count` and `profiling_stats` (min/max/null/distinct).
3. **AI drafts the semantic layer** (Schema Narrator) using naming heuristics + profiling stats + a sample of rows when the datasource's data-exposure level allows it (§4.1). Descriptions land in `ai_description`; the table's `documentation_status` becomes `draft`.
4. **Human review** — accept, edit, or regenerate. AI suggestions are shown next to the human's own text with **Accept / Describe again** actions, not as a wall of empty forms.
5. **Relationship classification** — same AI-draft → human-confirm pattern, applied to `TableRelation.relationship_role`.
6. **Client documentation** — uploaded documents are analysed into `DocInsight` drafts that feed every agent's prompt once present.
7. **KPI authoring links lineage** — a `ProjectKpi` can't reach `status = validated` without at least one `KpiMetricLineage` row; the Lineage Mapper proposes candidate columns.
8. **Readiness** (§5) — each table's `documentation_status` is computed; the KPI Extractor and Lineage Mapper only consider `ready` tables.
9. **Explore & document** — SQL Intelligence (`sqldev`) drafts queries prompted with the structural + semantic + relational context (§6); the `documentation` app composes the deliverable.

### 4.1 Heuristics the AI applies when drafting

These heuristics are part of the Schema Narrator's prompt (`_HEURISTICS` in `apps/catalog/narration.py`). The resulting classification is expressed in the description text.

| Signal | Drafted classification |
|---|---|
| Column is the table's PK, or is referenced by another table's FK | Business identifier |
| Numeric type, name matches `amount`/`total`/`qty`/`price`/`count`, not a key | Measure, with how it is typically aggregated (summed, averaged, …) |
| Date/datetime type, name matches `*_at`/`*_date`/`created`/`occurred` | When something happened |
| Name matches `status`/`type`/`category`/`flag` and `profiling_stats.distinct_count` is low | Status/category flag, with `value_domain` populated from the observed values |
| High row count, several outbound FKs, plural/event-shaped name | `table_role = transaction` / `event_log` |
| Low row count, mostly inbound FKs, singular/lookup-shaped name | `table_role = reference` |

Humans only need to correct the exceptions — and confirm the facts that are genuinely unrecoverable from data alone, above all the **grain statement**.

---

## 5. Readiness gating

Two levels, both computed, not self-reported.

**Per table** (`apps/catalog/readiness.py`) — `documentation_status` is recomputed on every `DsTable.save()` and is `ready` only when:
- `grain` is non-empty, and
- at least one column has `is_primary_key`, and
- every `TableRelation` touching this table is either `is_validated = True` or still `relationship_role = unknown`.

Otherwise it is `draft` once any documentation effort exists (`grain`, an `ai_description`, or a `table_role` other than `unknown`), else `not_started`.

**Downstream** — the KPI Extractor and the Lineage Mapper read only `ready` tables (`kpis/kpi_extractor.py`, `kpis/lineage_mapper.py`); the documentation `coverage_report` counts documented tables by this status. SQL Intelligence exposes each relevant table's `documentation_status` to the worksheet rather than blocking.

This is the actual efficiency lever: it's cheap to *skip* documentation, expensive to *debug* a query with the wrong grain three steps downstream.

---

## 6. From documentation to code — the source dialect

A project's datasources are PostgreSQL, SQL Server, or an API (REST/OData) flattened into tables and queried through DuckDB ([`API_DATASOURCES.md`](./API_DATASOURCES.md)). SQL Intelligence always writes in the **source's own dialect**, read-only, and the documentation has to feed it correctly:

| | Source query |
|---|---|
| Dialect | T-SQL (SQL Server), PostgreSQL, or DuckDB for an API datasource — given by the datasource's connector |
| Reads context from | Structural layer (exact identifiers, types), semantic + relational layers, client documentation insights |
| Produces | A single read-only `SELECT`/CTE, previewed against the source (capped rows, timeout) |
| Gets it wrong if... | The agent doesn't know which dialect it's talking to (`TOP` vs `LIMIT`, `GETDATE()` vs `now()`, `[brackets]` vs `"quotes"`), or grain/measures aren't documented |

The dialect is always passed to the agent explicitly rather than inferred from context.

### Worked example

Source: PostgreSQL, tables `orders`, `customers`, `products`, documented as follows (classification expressed in each column's description):

| Table | grain | table_role | key columns |
|---|---|---|---|
| `orders` | One row per order line item | `transaction` | `order_id` (business key), `customer_id` → FK, `product_id` → FK, `quantity` (measure, summed), `unit_price` (measure, averaged), `ordered_at` (event date) |
| `customers` | One row per customer | `reference` | `customer_id` (business key), `region` (category), `signup_date` (date) |
| `products` | One row per product SKU | `reference` | `product_id` (business key), `category` (category) |

Revenue per region over the last day (PostgreSQL dialect):

```sql
SELECT c.region, SUM(o.quantity * o.unit_price) AS revenue
FROM orders o
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.ordered_at >= now() - interval '1 day'
GROUP BY c.region;
```

The same source hosted on SQL Server would need, for the identical intent:

```sql
SELECT c.region, SUM(o.quantity * o.unit_price) AS revenue
FROM orders o
JOIN customers c ON c.customer_id = o.customer_id
WHERE o.ordered_at >= DATEADD(day, -1, GETDATE())
GROUP BY c.region;
```

Every decision baked into that SQL — grain (one row per order line, so `SUM` is correct), what's a measure (`quantity`, `unit_price`) vs. a key (`customer_id`, `product_id`) — came from documentation, not from the agent inferring it from column names. That documentation lives in the description text, and the SQL agent reads intent from it the same way a human would.

---

## 7. How this powers business rules and lineage

`KpiMetricLineage` (§3.4) turns "the business wants to see revenue by region" into a traceable definition: the KPI points at `orders.unit_price` × `orders.quantity` (aggregation `sum`) grouped by `customers.region`. A KPI can only be marked `validated` once it has at least one lineage row — so by construction, a validated KPI points at real columns. The project lineage endpoint (`GET /api/v1/projects/{id}/lineage/`) exposes KPI → columns and final query → tables.

The business-oriented `description` fields pay off again here: they are the natural source for the glossary and data dictionary of the generated documentation.
