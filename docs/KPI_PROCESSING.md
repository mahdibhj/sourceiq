# KPI Processing — from business documents to a KPI catalog business users trust

> Companion to [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) (which documents the *data*) and [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) (which specifies the **KPI Extractor** and **Lineage Mapper** agents). This doc is the detail behind those: how a Word/PDF/Excel document uploaded by a business stakeholder becomes a small number of precisely-named, source-traceable, computable KPIs — and how that catalog is presented so a non-technical reader can trust it at a glance. Backend home: `apps/kpis`. Data model: `KpiDomain`/`DocResource`/`ProjectKpi`/`KpiMetricLineage` (canonical fields in [`ARCHITECTURE.md`](./ARCHITECTURE.md)).

---

## 1. The problem this solves

Business KPI documents are written for humans, not databases. A finance team's Word doc says things like *"Gross Margin is Revenue minus COGS, divided by Revenue, tracked monthly"* — accurate, but neither structured nor connected to any actual column in any actual table. Two failure modes to avoid, symmetrically:

- **Too literal, not useful**: dumping the raw extracted text into a KPI list nobody reads. A KPI catalog that's just "here's what the PDF said" isn't more useful than the PDF.
- **Too clever, not trustworthy**: an LLM inventing a plausible-sounding KPI the document never stated, or silently guessing which columns compute it. The first time a business user finds a KPI that doesn't match their document, they stop trusting the whole catalog.

The design answer, consistent with every other agent ([`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md), "Shared foundations"): **ground everything in a real source, decide nothing without a human, make the connection to real data structurally required.** `ProjectKpi.doc_resource`, `ProjectKpi.source_excerpt` and `KpiMetricLineage` form a verifiable chain: *this exact sentence, in this exact document* → *this KPI* → *these exact columns, in this exact table*.

---

## 2. The pipeline, end to end

```
Upload (Word/PDF/Excel) ──▶ Extract raw text (deterministic) ──▶ extraction_status=done
                                                                          │
                                                                          ▼
                                                          KPI Extractor (agent, async)
                                                                          │
                                                                          ▼
                                        draft ProjectKpi candidates, each doc_resource-linked
                                                                          │
                                              human reviews: accept / edit / reject / resolve duplicate
                                                                          │
                                                                          ▼
                                                          Lineage Mapper (agent, sync)
                                                                          │
                                                                          ▼
                                          suggested KpiMetricLineage rows against real DsColumns
                                                                          │
                                                  human confirms/edits lineage (manual picker fallback)
                                                                          │
                                                                          ▼
                                            KPI reaches status=validated (requires ≥1 lineage row)
                                                                          │
                                                                          ▼
                                KPI catalog: grouped by domain, coverage visible at a glance
```

Only upload → text extraction is automatic; every other step is a human clicking extract/accept/edit/reject/validate — "agent-assisted at every step, agent-decided at none."

---

## 3. Data model

- `KpiDomain` (name, code, description)
- `DocResource` (project, title, file, file_type, extracted_text, extraction_status, extraction_error, uploaded_by, uploaded_at)
- `ProjectKpi` (project, domain, doc_resource, name, description, formula, granularity, status, `source_excerpt`, `duplicate_of`, `is_archived`, `archived_at`, created_by, created_at, updated_at)
- `KpiMetricLineage` (kpi, ds_column, role, aggregation, created_at — unique on kpi+ds_column+role)

**`ProjectKpi.source_excerpt`** is the 1–2 sentence verbatim quote from `DocResource.extracted_text` the KPI Extractor grounded the candidate in. `doc_resource` gives traceability to *which document*; `source_excerpt` to *which sentence*, so a reviewer can verify a candidate in seconds without re-reading the whole document.

**`KpiDomain` seeding.** A starter set is seeded by migration `RunPython` (`kpis/migrations/0002_seed_kpi_domains.py`): `finance`, `sales`, `operations`, `marketing`, `customer`, `hr`. Domains are platform-wide (no project/org FK), so creating one is admin-only (`/admin/`) — a public create endpoint would let one organization's custom domain appear in every other project's picker.

---

## 4. Document ingestion & text extraction (deterministic — `extract_document_text`)

**Purpose.** Turn an uploaded file into text the KPI Extractor can read. No AI here — this is parsing. The parsers are shared with `apps.knowledge` (`knowledge/parsers.py`).

**Word (`.docx`) — `python-docx`.** Business KPI docs define metrics either as prose paragraphs or as tables ("KPI | Definition | Formula | Owner"). Both are extracted, but **tables are not flattened into prose** — each is serialized as a markdown table in the extracted text, because column alignment is a strong signal for the extractor. Heading structure (Word Heading 1/2/3 styles) is kept as `#`/`##` prefixes: KPI docs are often organized by section headers that match a business domain ("## Sales Metrics").

**PDF — `pdfplumber`.** Same table-preserving approach via `page.extract_tables()`. **Not all PDFs have an extractable text layer.** A scanned document is detected deterministically (too few extracted characters per page) and `extraction_status = failed` with a specific reason — *"This PDF appears to be scanned/image-based — no extractable text found. OCR isn't supported yet."* — rather than silently producing empty text.

**Excel — `openpyxl`.** Excel KPI trackers are already tabular (one row per KPI). They are read as rows/columns and serialized to the **same markdown-table shape** as Word/PDF tables, so the KPI Extractor always receives one consistent shape (prose + markdown tables) and needs one prompt design, not three.

**Idempotency.** Re-running extraction on a `DocResource` overwrites `extracted_text` — there's no human-owned field on `DocResource` to protect. Re-running the *KPI Extractor* on a document whose candidates were already reviewed does not silently duplicate them (duplicate detection, §5).

---

## 5. KPI Extractor — turning text into candidates worth a human's time

**Reads** ([`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) §3): `DocResource.extracted_text`, the real `KpiDomain` codes, and a summary of the project's `ready` tables — so a candidate like "orders per region" is extracted with a sense of what's representable in this project's data.

**Extraction heuristics:**
- **Narrow and precise beats broad and vague.** "Track sales performance" is a document being vague, not a KPI. The extractor produces several narrow, clearly-named candidates ("Monthly Recurring Revenue", "New Customer Count", "Average Deal Size") rather than one catch-all — a narrow candidate is a five-second reject if wrong; a vague one costs a reviewer real thinking time.
- **Business language, not technical language, in both `description` and `formula`.** `formula` stays free text (§7) and reads like *"Gross Margin % = (Revenue − Cost of Goods Sold) ÷ Revenue"*, not a half-formed SQL fragment.
- **Ground every candidate in the text, never invent one.** `source_excerpt` makes this checkable: if a candidate's excerpt doesn't say what the candidate claims, the error is visible.
- **`domain` must be a real `KpiDomain.code`.** The agent classifies into what exists.

**Duplicate detection.** Before inserting, each candidate's `name` is compared with the project's existing KPIs in the same domain (rejected and archived ones excluded) using `difflib.SequenceMatcher` on lowercased names (threshold 0.82). It catches near-identical restatements ("Gross Margin %" vs "Gross Margin"), not genuinely reworded duplicates. A match is neither silently created nor dropped: the candidate is inserted with `duplicate_of` set and shown in the KPI drawer as **"Possible duplicate of «Gross Margin %»"**, with three choices (`POST /api/v1/kpis/{id}/resolve-duplicate/`):
- **Accept as new** (`accept_new`) — clears the flag;
- **Merge** (`merge`) — keeps the existing KPI untouched and discards the new candidate;
- **Discard** (`discard`) — deletes the candidate.

`doc_resource` is a single FK, so a merge does not attach the new document as an additional source of the existing KPI.

**Writes.** `ProjectKpi` rows: `name`, `description`, `formula` (free text), `granularity`, `domain`, `source_excerpt`, `status = draft`, `doc_resource`. These are all "cheap to regenerate" fields, so there's no separate `ai_description`-style shadow field: accepting a draft KPI *is* the acceptance action.

---

## 6. Lineage Mapper

There is no structured column role on `DsColumn` (classification lives in the description text), so the agent reasons from description text + profiling shape to judge which columns plausibly fill the KPI's numerator/denominator/filter/grouping roles — the same judgment a human reviewing the catalog would make, scoped to one KPI's formula. A numeric column whose description says "unit price" and whose profiling shows continuous, non-key values is as identifiable as a measure this way as it would be through a stored role.

**Two passes, bounded.**
1. A table-relevance pass reads every `ready` table (schema/table name, description, `business_entity`, `grain` — no columns) and asks the LLM to rate each table's likelihood (0–100) of containing relevant columns. Tables scoring ≥ 5 (`TABLE_RELEVANCE_THRESHOLD`) **and** ranking in the top 15 (`TABLE_TOP_N`) move on.
2. A column pass reads every documented column (non-empty `description`/`ai_description`) of the retained tables, with its `profiling_stats` (data type, `distinct_count`, `null_count`, `min`/`max`), and assigns role and aggregation.

Both bounds are needed: without the first pass the column prompt would grow with every documented column in the project, and the floor alone does not bound a large catalog where many tables are plausibly relevant. The top-15 cap bounds the worst-case prompt size regardless of catalog size.

**Writes.** Nothing directly: `GET /api/v1/kpis/{id}/lineage-suggestions/` returns unsaved suggestions (`ds_column`, `role`, `aggregation`) for the human to accept; accepted ones are added with `POST /api/v1/kpis/{id}/lineage/`. Synchronous — two short LLM calls, run inline.

**Guardrail.** If no column set plausibly satisfies the formula — including when no table clears the relevance pass or no `ready` table has documented columns — the agent returns an empty suggestion list with an explicit `insufficient_data_reason`, shown as a blocker to resolve (usually: document that table first), never a silent empty result.

---

## 7. Keeping the stated formula and the actual lineage honest

Nothing parses `ProjectKpi.formula` (free text) against the `KpiMetricLineage` rows that compute it, and `formula` is deliberately not forced into an expression grammar — doing that before a human has confirmed the KPI is worth tracking would spend effort on candidates that get rejected anyway.

Instead, once lineage rows exist, the KPI detail drawer shows a read-only **"Computed from"** preview built from them — e.g. `SUM(orders.amount) ÷ COUNT(DISTINCT orders.customer_id)` — next to the human-written `formula`. It validates nothing computationally; it makes a mismatch between "what the document said" and "what got linked" visually obvious to the reviewer.

---

## 8. Readiness — a two-level gate, like catalog tables

**KPI-level:** `draft → validated` requires ≥1 `KpiMetricLineage` row — enforced server-side ("A KPI cannot be validated without at least one linked column.", HTTP 400), not just by a disabled button.

**Project-level:** lineage suggestions only come from columns of `ready` tables, so a validated KPI points at documented, computable data. The project Data Lineage view (`GET /api/v1/projects/{id}/lineage/`, KPI → columns) reads that chain back.

---

## 9. Presentation

Screen mechanics: [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md) §10. The principles behind it:

- **Group by domain first, not by status or date.** A business user thinks "what are our Sales metrics", not "what got added this week". Domain tabs are the primary navigation; status is secondary.
- **Coverage is a first-class number.** The KPI list states *"12 of 18 KPIs validated."* — the KPI-catalog equivalent of the catalog's readiness pills.
- **Every KPI row shows its trust chain, not just its name.** Status pill, business-language formula, a lineage indicator ("✓ 2 linked" vs. "⚠ not linked"), and in the detail drawer a "Sourced from *Q3_KPI_Definitions.docx*" block with the exact quote. A KPI that can't show where it came from looks visibly less trustworthy.
- **Formula in business language first, technical form second.** The stated `formula` is the headline; the lineage-derived "Computed from" preview (§7) is supporting detail.

---

## 10. Worked example

1. Finance uploads `Q3_KPI_Definitions.docx` — a Word doc with a table `KPI | Definition | Formula | Frequency`, four rows including *"Gross Margin % — Profitability after cost of goods — Revenue minus COGS, divided by Revenue — Monthly."*
2. `extract_document_text` runs: the table becomes a markdown table in `extracted_text`, headings become `#`/`##` markers, `extraction_status = done`.
3. A human clicks "Extract KPIs with AI": the KPI Extractor produces 4 draft candidates. One — *"Gross Margin"* — closely matches an existing KPI *"Gross Margin %"* from a prior upload; it is flagged as a possible duplicate.
4. The reviewer merges the duplicate (the existing KPI is kept, the candidate discarded), accepts the others, and rejects one that turns out to be a policy note, not a metric.
5. For *"Average Deal Size"*, the reviewer clicks "Suggest with AI": the Lineage Mapper reads documented columns on `ready` tables and proposes `orders.amount` (role: numerator, aggregation: avg) and `orders.id` (role: grouping, aggregation: count_distinct).
6. The reviewer accepts the suggestions and validates. Status becomes `validated` — the server accepts the transition because lineage now has ≥1 row.
7. In the KPI catalog, *"Average Deal Size"* shows its Sales domain tab, a validated status pill, "✓ 2 linked", a "Computed from" preview next to its stated formula, and the quote from *Q3_KPI_Definitions.docx* it came from.

---

## 11. Limitations

- **No OCR for scanned PDFs** — extraction fails explicitly with an actionable message (§4).
- **`formula` stays free text** (§7); the "Computed from" preview is the proportionate check.
- **Duplicate detection is string similarity** (§5), not semantic; reworded duplicates are missed.
- **A merge keeps one `doc_resource`** (§5) — the discarded candidate's document is not recorded on the kept KPI.
- **Manual lineage picker** is a cascading datasource → table → column picker, not a project-wide fuzzy column search (there is no cross-datasource column-search endpoint); the AI-suggested path is the primary flow.
- **No bulk actions on KPIs** — status changes and archive/unarchive are one KPI at a time, through the detail drawer.

---

## 12. Drag-reorder — domain tabs and KPI rows

Both the domain-tab order and each domain's KPI-row order are drag-reorderable and persisted **per (user, project)** — each user keeps their own order for a given project, on any device. This is backed by a generic model, `ProjectUiOrder` (`apps.projects`), not a `kpis`-local one: the store is an opaque `(user, project, scope) → order[]` triple that never interprets `scope`, so it can back reordering elsewhere with other scopes, no migration needed.

**Scopes:** `"kpi_domains"` for the domain-tab order (items are `KpiDomain.code` strings) and `` `kpi_lines:<domain_id>` `` for one domain's KPI-row order (items are `ProjectKpi.id`, stringified) — one row per domain a user has reordered.

**Staleness is resolved by the frontend.** `ProjectUiOrder` never validates that a stored id still exists — a KPI can be archived (§13) or moved to another domain after an order was saved. On every read the frontend computes the effective order with `mergeOrder(storedOrder, liveIds)` (`frontend/lib/utils/mergeOrder.ts`): ids no longer live are dropped, and live ids not yet in the stored order are appended in their default order. This keeps `apps.projects` free of any dependency on `apps.kpis`.

**Endpoints.** `GET`/`PUT /api/v1/projects/{id}/ui-order/{scope}/` — any project member, including a `viewer` (`IsProjectMember`, not the module × verb grid): it is a personal display preference scoped to the requesting user, not project content.

**Frontend.** `SortableTabs` (`components/ui/sortable-tabs.tsx`) and `SortableRows`/`SortableRow` (`components/ui/sortable-row.tsx`) are generic dnd-kit primitives, kept separate from the shared `Tabs` component. The KPI screen (`kpis-explorer.tsx`) uses them through `useUiOrder`/`useSaveUiOrder`. `useSaveUiOrder` is optimistic: `onMutate` writes `{ scope, order }` to the `["ui-order", projectId, scope]` cache synchronously (cancelling any in-flight fetch first), so the dropped item doesn't snap back while the `PUT` is in flight; `onError` restores the previous value.

---

## 13. Archiving — hiding a KPI without deleting it

Duplicate resolution's `discard`/`merge` hard-delete a row — right for a just-extracted candidate that was never real, wrong for a KPI that mattered once (audit trail, `LLMCallLog` history referencing it, `KpiMetricLineage` provenance).

`ProjectKpi.is_archived` (bool, default `False`) + `archived_at` implement a soft-delete, deliberately *not* folded into `status` (draft/validated/rejected): a `validated` KPI can be archived without losing its validated state, and un-archiving restores it exactly as it was, lineage included.

**What "hidden" means:**
- `GET /api/v1/projects/{id}/kpis/` excludes archived rows by default; `?archived=true` returns *only* archived rows (the "Archived" view) — never a mixed list.
- `GET`/`PATCH /api/v1/kpis/{id}/` return 404 for an archived KPI, and so do the lineage/duplicate-resolution actions on it — only `archive`/`unarchive` remain reachable (`KpiDetailViewSet.get_object`).
- Every downstream reader that treats "validated KPI" as "this KPI matters now" filters `is_archived=False`: the project dashboard's `approved_kpi_count`, the project Data Lineage, the documentation's KPI blocks, and the KPI Extractor's duplicate check (a new candidate is not flagged as a duplicate of an archived KPI the reviewer can't open).

**Endpoints.** `POST /api/v1/kpis/{id}/archive/` and `.../unarchive/` — each rejects (400, `code: already_archived`/`not_archived`) if the KPI is already in the target state; gated like every other write on the viewset (`HasModulePermission(Module.KPIS)`, `edit` verb — [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md)).
