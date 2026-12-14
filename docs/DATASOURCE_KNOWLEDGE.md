# Datasource Knowledge

> Django app: `apps.knowledge` · Frontend: the **Documentation** panel of the Datasource Dashboard in the
> Catalog Explorer
> Companion to [`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md) (the datasource
> documentation model) and [`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) (the documentation
> agents, to which this module adds one agent **and** new inputs).
>
> **Not to be confused with `apps.documentation`** ([`DOCUMENTATION_MANAGEMENT.md`](./DOCUMENTATION_MANAGEMENT.md)),
> which composes a project's PDF/Word *deliverable*. This module ingests documentation *provided by the
> client* about their databases. The two meet only in §11.

---

## 1. Purpose

Introspection says *what exists* (tables, columns, types, FKs) but not *what it means* — the grain, the
difference between a numeric identifier and a measure, the business rules (see
[`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md)). The Schema Narrator fills that gap by
**inferring** from names, profiling and a few sample rows.

In practice, that knowledge often already exists — in an Excel data dictionary, a Word functional spec,
an internal wiki page, a screenshot of a data model. This module lets users attach those documents to a
datasource (PDF, Word, Excel, URL, image, pasted text), analyzes and structures them, classifies what is
useful for which consumer, and feeds the structured result to the AI agents. **The agents stop guessing
and start reading.**

The gain is substantial. "`OINV` = validated customer invoices, one row per invoice, always filter
`Canceled = 'N'`" is exactly the kind of fact that cannot be recovered reliably from names and types —
and that, guessed wrong, produces SQL that *runs* but is *wrong*.

Design choices:

| Question | Choice |
|---|---|
| Where the model lives | A dedicated app, `apps.knowledge`, attached to `DataSource`. `kpis.DocResource` (project-level business documents) is unchanged |
| Images | **Vision LLM**: `generate_structured` accepts `images=`; the image is transcribed to Markdown, then follows the common pipeline |
| Unreviewed insights | **Consumed by agents, but labelled "UNVERIFIED"**, ranked after accepted ones. A per-datasource flag enables strict mode |
| Deliverable | Two blocks in Documentation Management: source-document inventory, and sourced glossary/business rules |

---

## 2. Concepts

Three objects, and one principle linking them.

- **Document** (`DsDocument`) — a file, a URL or pasted text, attached to a `DataSource`.
- **Section** (`DocSection`) — the deterministic split of a document; the unit of analysis and the anchor
  for quotes.
- **Insight** (`DocInsight`) — **an atomic, typed unit of knowledge, attached by real foreign key to an
  actual `DsTable`/`DsColumn`.** This is what agents consume.

> **Central principle — atomic insights, never raw text.**
> Storing `extracted_text` and pasting it into prompts does not scale: an 80-page PDF × every agent.
> Provider prompt-size limits are a real constraint in this codebase — they are the reason for
> `TABLE_TOP_N = 15` in `sqldev/agent.py` and `kpis/lineage_mapper.py`, and for
> `QueryExec.relevant_tables`. Injecting raw documents would make that problem worse.
>
> An insight is 1–3 sentences and carries an FK. When the Schema Narrator documents `OINV`, it does not
> receive 80 pages: it receives the few insights attached to `OINV` — a few hundred characters, with
> their provenance.

The FK is also a **structural guard-rail**, in the sense of
[`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) *Shared foundations* #2: the LLM *proposes* a
table name; a Python pass *resolves* it against the real catalog afterwards. A hallucinated name never
becomes an FK — it becomes an unattached insight that will never enter the prompt of a table it does not
match. Prompt instructions can be ignored; foreign keys cannot.

---

## 3. Models (`apps/knowledge/models.py`)

### 3.1 `DsDocument`

| Field | Type | |
|---|---|---|
| `datasource` | FK → `datasources.DataSource`, `related_name="documents"` | |
| `title` | Char(255) | Entered, or derived from the file name / the page `<title>` |
| `source_kind` | Choice(`file`/`url`/`pasted_text`) | |
| `file` | FileField, null | Local media storage, shared by the backend and Celery containers |
| `url` | URLField(1000), blank | |
| `content_type` | Choice(`pdf`/`word`/`excel`/`image`/`html`/`markdown`/`text`) | Derived from the extension for files (`pdf`, `doc/docx`, `xls/xlsx/xlsm`, `csv/txt`, `md/markdown`, `png/jpg/jpeg/webp/gif`, `html/htm`) |
| `content_hash` | Char(64), indexed | SHA-256 of the extracted text. Idempotence: re-ingesting unchanged content does not rebuild sections |
| `extracted_text` | Text | |
| `extraction_status` | Choice(`pending`/`done`/`failed`) | Same vocabulary as `kpis.DocResource` |
| `extraction_error` | Text | Readable reason — never an empty `extracted_text` without explanation |
| `analysis_status` | Choice(`pending`/`extracting`/`analyzing`/`analyzed`/`failed`) | State of the whole pipeline (§5) |
| `analysis_error` | Text | Failure reason; also carries the truncation warning on an `analyzed` document (§6) |
| `summary` | Text | Written by the Document Analyst (roll-up, §6) |
| `usage_tags` | JSON (list) | Union of its sections' tags — derived, for filtering/display |
| `language` | Char(10) | Detected, so the summary is written in the document's language |
| `uploaded_by` | FK → user, null | |
| `created_at` / `updated_at` | | |

### 3.2 `DocSection`

| Field | Type | |
|---|---|---|
| `document` | FK → `DsDocument`, `related_name="sections"` | |
| `order` | PositiveInt | |
| `heading` | Char(500) | Nearest Markdown heading |
| `page_ref` | Char(50) | "p. 12", sheet name, heading trail |
| `text` | Text | |
| `char_count` | PositiveInt | |
| `usage_tags` | JSON (list) | AI classification at section level |

### 3.3 `DocInsight`

| Field | Type | |
|---|---|---|
| `document` | FK → `DsDocument`, `related_name="insights"` | |
| `section` | FK → `DocSection`, null | Where the quote comes from |
| `kind` | Choice — see below | |
| `statement` | Text | 1–3 sentences, usable as-is in a prompt |
| `evidence` | Text | **Verbatim quote** from the document. Traceability and at-a-glance verification — same role as `ProjectKpi.source_excerpt`. Read-only for reviewers |
| `usage_tags` | JSON (list) | §4 |
| `ds_table` | FK → `catalog.DsTable`, null, `related_name="doc_insights"` | Resolved afterwards, never written by the LLM |
| `ds_column` | FK → `catalog.DsColumn`, null, `related_name="doc_insights"` | |
| `proposed_target` | Char(255) | The name the LLM proposed, kept even when it does not resolve — so the information is flagged rather than lost |
| `confidence` | Float 0–1 | |
| `status` | Choice(`draft`/`accepted`/`rejected`), default `draft` | |
| `reviewed_by` / `reviewed_at` | | |
| `created_at` | | |

Indexes on `(ds_table, status)` and `(ds_column, status)`.

`kind`: `glossary` · `business_rule` · `join_rule` · `grain` · `calculation` · `constraint` ·
`quality_caveat` · `naming_convention` · `kpi_definition` · `ingestion_rule` · `other`.

These kinds are not decorative: consumers filter on them (§7).

### 3.4 Field on `datasources.DataSource`

| Field | Type | |
|---|---|---|
| `use_unreviewed_insights` | Bool, default `True` | Per-datasource strict mode: when `False`, only `accepted` insights enter prompts. Exposed by the datasource API serializer |

---

## 4. Classification taxonomy

Tags map **to the platform's actual consumers** — otherwise classification would be decorative, pretty in
the UI and wired to nothing.

| Tag | Consumer | Example |
|---|---|---|
| `catalog_doc` | Schema Narrator | "`OINV` = validated customer invoices, one row per invoice" |
| `relationships` | Relationship Interpreter | "`INV1.DocEntry` always points to `OINV.DocEntry`" |
| `kpi` | KPI Extractor, Lineage Mapper | "Net revenue excludes credit notes (`DocType = 'C'`)" |
| `sql_dev` | SQL Dev agent | "Always filter `Canceled = 'N'`", dialect pitfalls |
| `deliverable` | Documentation Management | Context, glossary, constraints worth publishing |
| `other` | — | Classified but with no consumer — visible in the UI, never injected |

**Fixed enum, no free tags**: an agent branches on them, so a value invented by the LLM would be consumed
by nobody. Unknown tags returned by the model are dropped; an unknown `kind` is stored as `other`.

Classification happens **at section and insight level** (where it is actionable); the document level is
only a union, for UI filtering.

---

## 5. Ingestion pipeline

Four stages, three of them deterministic. The separation matters: splitting, hashing and identifier
resolution are testable without mocking an LLM.

### A. Ingestion → `extracted_text` (deterministic, Celery)

| `source_kind` / `content_type` | Processing |
|---|---|
| `pdf`, `word`, `excel` | Parsers in `apps/knowledge/parsers.py`, shared with `apps/kpis/extraction.py` (a thin wrapper that imports them and keeps its own status handling). Tables are kept as Markdown — data dictionaries are overwhelmingly tabular. For this module, `extract_pdf(page_markers=True)` interleaves `<!-- page N -->` markers so sections can cite an honest page reference; the marker option is off by default, so KPI extraction output is unchanged |
| `text`, `markdown` | Direct |
| `html` (URL) | `requests` + `beautifulsoup4`; navigation, scripts, headers/footers and forms are stripped, headings converted to `#`/`##` |
| `image` | Vision transcription (§12) → structured Markdown, then the common pipeline. The image is downscaled to at most 1600 px before sending |
| PDF without a text layer | Explicit `ExtractionFailed` |

An empty extraction is always a failure with a reason ("No readable text found in this document."),
never a `done` document with no text.

**URL guard-rails** (`apps/knowledge/fetching.py`) — a user-supplied URL is an outbound request from the
server:

- `http`/`https` schemes only;
- DNS resolution, then **every** resolved address is checked with `config.network.is_blocked_ip` —
  private, loopback, link-local and reserved addresses are refused (anti-SSRF; otherwise the app becomes
  a proxy into its own network);
- 15 s timeout, 10 MB response cap, at most 3 redirects, each hop re-validated;
- **no crawling**: one URL = one page;
- a JavaScript-rendered page yields little text → an explicit message suggesting to save the page as
  PDF and upload it, never an empty `done` document.

**Idempotence** — if the new `content_hash` equals the stored one and sections exist, ingestion leaves
the sections (and the insights under review) untouched unless forced.

### B. Sectioning (deterministic, `apps/knowledge/sectioning.py`)

Split on Markdown headings when there are any (the Word extractor produces them), otherwise by page or
sheet, otherwise by a target size of ~2,000 characters (hard maximum 4,000). No overlap.

- A Markdown table is **not split** unless it exceeds the maximum size on its own (a 400-row
  dictionary); in that case it is cut into chunks and **the header row is repeated in every chunk** —
  without it, a chunk is a grid of unlabelled strings.
- A section **never spans two pages**: merging two short pages would make a quote announce "p. 1" while
  citing page 7. More sections, but a true reference.

### C. AI analysis — the Document Analyst agent (§6)

One Celery task per document; inside it, one LLM call per batch of 4 sections (batching saves round
trips without bloating the prompt). Then one roll-up call for the document's `summary` and `language`.

### D. Human review

Insights grouped by target table, Accept / Edit / Reject. `draft` insights are **already consumed** by
agents while awaiting review, labelled as unverified (unless the datasource is in strict mode).

---

## 6. The Document Analyst agent (`apps/knowledge/analyst.py`)

An additional agent of the documentation pipeline; it follows the conventions of
[`DATASOURCE_DOC_AGENTS.md`](./DATASOURCE_DOC_AGENTS.md) (call through
`apps.llm.client.generate_structured`, Celery task, *draft, never decide*).

**Goal.** Turn sections of text into typed, classified, catalog-anchored insights.

**Reads.** The batch's section texts (each introduced as `### SECTION id=N`, with its heading on a
separate line); the datasource's table list (`schema.table` + short description) to allow anchoring; the
datasource's database type.

**Writes.** `DocSection.usage_tags`, `DocInsight` rows in `status = draft`, then
`DsDocument.summary` / `usage_tags` / `language`.

**Requested output** (structured JSON): per section, its `usage_tags`; per insight, its `section_id`,
`kind`, `statement`, `evidence`, `usage_tags`, `confidence`, and an optional textual `target` (`"OINV"`,
`"OINV.DocTotal"`). Statements must be written **in the language of the section text** — they are
published as-is in client deliverables, next to their original quote.

**Section resolution.** `section_id` is accepted as an integer, a numeric string, or a label containing
the id; when a batch contains a single section, it is used as the fallback. An insight is never dropped
just because the model echoed the section label instead of the id.

**Identifier resolution — a Python pass after the LLM** (`apps/knowledge/resolution.py`, `CatalogIndex`).
`target` is resolved against the real catalog, case-insensitively on every part (schema, table, column):
qualified name first, then the bare table name when it is unique within the datasource. An **ambiguous**
name (two schemas, same table name) is not guessed: it stays unresolved. Unresolved →
`ds_table`/`ds_column` are `NULL`, `proposed_target` is kept, and the UI shows the target as not
recognized — a useful signal (the document may describe a table not yet introspected), not silent waste.

**Guard-rails.**

- `evidence` must be an extract **actually present** in the section text — checked in Python
  (whitespace-normalized match). An insight whose quote is not found in the source is discarded: that is
  the signature of an invention.
- `confidence` is capped at 0.5 when `target` does not resolve — the server does not trust the number
  announced by the model (same logic as the Relationship Interpreter's server-side cap).
- The agent **never** writes `DsTable.description`/`ai_description` or any catalog field. It feeds other
  agents' prompts (§7); those agents, reviewed by a human, do the writing.
- `kind` and `usage_tags` are constrained to the enums (§4).

**Failure modes and responses.**

| Failure | Response |
|---|---|
| The document is a commercial contract with no technical content | The agent may return zero insights. The document stays `analyzed` with `usage_tags = []` — a document with no documentary value is a result, not an error |
| The document is outdated and contradicts the real schema | Not detectable at ingestion. Handled at consumption time: consumer prompts state that structural facts take precedence (§7.2) |
| A 400-row dictionary table would produce 400 insights | Cap of **150 insights per document**; the agent is told to prioritize what cannot already be deduced from the schema. Beyond the cap, analysis stops and the warning is stored in `analysis_error` while the status stays `analyzed`; the UI shows it as a warning, not an error — never a silent cut |
| The same fact appears in two documents | Deduplicated by `(kind, ds_table, normalized statement)` at injection time, not at write time: both documents keep their trace, the prompt sees the fact once |

**Re-analysis** deletes only `draft` insights. Accepted or rejected insights are not undone by a
re-analysis.

---

## 7. Injection into agents

### 7.1 One helper (`apps/knowledge/context.py`)

```python
def insights_block(
    *,
    datasource=None,        # exactly one of datasource / project
    project=None,
    usage_tag=None,         # the calling consumer's tag
    tables=None,            # DsTable objects or ids in play
    columns=None,           # DsColumn objects or ids in play
    kinds=None,             # optional filter on DocInsight.kind
    max_items=12,
    max_chars=3000,
    include_general=True,
) -> str:
    """Returns a prompt-ready text block, or "" when there is nothing to say."""
```

It is split into `select_insights(...)` (returns the selected insights — used by callers that need to
count them) and `render_insights(insights, max_chars)` (formats them), so every caller goes through the
same budget and labelling.

**Scope.** `datasource=` for most agents; `project=` for agents that reason across every datasource
(KPI Extractor, Lineage Mapper). Since `use_unreviewed_insights` is per datasource, the permission is a
join condition, not a Python branch: a project-scoped call can span one permissive and one strict
datasource.

**Which insights.** Naming no tables or columns means "everything in scope is relevant". Naming them
narrows to insights attached to those tables/columns **plus** datasource-wide insights (unless
`include_general=False`). "Datasource-wide" means the model stated **no target at all**
(`proposed_target = ""`); an insight that named a target that could not be resolved is *not* general,
so it is never spread into every table's prompt.

**Ranking.** Specific before general (attached to a column in play, then to a table in play), then
accepted before draft, then by decreasing confidence. Hard character budget. Deduplicated (§6).

Rendered format:

```
Documentation provided by the client about this database. Where it contradicts the structural facts
above (types, keys, profiling, real rows), the structural facts win — say so in your answer rather
than silently choosing one.
Lines marked UNVERIFIED have not been reviewed by a human yet; weigh them accordingly.
- [business rule] OINV — Cancelled invoices carry Canceled = 'Y' and must be excluded from any
  revenue calculation. (source: SAP functional spec, p. 12 — validated)
- [grain] OINV — One row per invoice, never per invoice line. (source: Data dictionary.xlsx,
  Sales — UNVERIFIED)
```

Budget, UNVERIFIED labelling and provenance are handled in one place.

**Empty in, empty out.** A datasource with no documentation returns `""`, so existing agents' prompts are
byte-identical to what they are without this module. This is covered by tests.

### 7.2 Shared prompt rule

The header above (`context.HEADER`) carries the rule once: when client documentation contradicts
structural facts (types, keys, profiling, real rows), the structural facts win, and the contradiction is
to be reported rather than silently resolved. It is the answer to this module's main risk: client
documentation written years ago describing a schema that has since changed.

### 7.3 Injection points

| Agent | File | What it additionally receives |
|---|---|---|
| Schema Narrator (table, columns) | `catalog/narration.py` | `usage_tag=catalog_doc`, `tables=` / `columns=` being narrated (10 items, 2,500 chars) |
| Schema Narrator (datasource) | `catalog/narration.py` | The `summary` of up to 8 documents tagged `catalog_doc` — document summaries, at the same altitude as the table summaries it works from |
| Relationship Interpreter | `catalog/relationship_interpreter.py` | `usage_tag=relationships`, `kinds=[join_rule, grain, constraint]`, `tables=` the related tables (10 items, 2,000 chars) |
| KPI Extractor | `kpis/kpi_extractor.py` | Project scope, `usage_tag=kpi`, `kinds=[kpi_definition, calculation, business_rule]` (10 items, 2,000 chars) — alongside the business document being extracted |
| Lineage Mapper | `kpis/lineage_mapper.py` | Project scope, `usage_tag=kpi`, `kinds=[calculation, kpi_definition, business_rule, glossary]`, `tables=`/`columns=` the candidates already filtered (10 items, 2,000 chars) |
| SQL Dev — relevant tables | `sqldev/agent.py::_documentation_hints` | `usage_tag=sql_dev` across the datasource (10 items, 1,500 chars) — a table named in the client's documentation is a strong relevance signal |
| SQL Dev — chat | `sqldev/agent.py::client_documentation` | `documented_rules(query_exec)`: `usage_tag=sql_dev`, `tables=query_exec.relevant_tables` (12 items), rendered within 3,000 chars |

Imports from `catalog` into `knowledge` are **local to the functions**, not module-level: `knowledge`
comes after `catalog` in the app dependency order (its models FK into `DsTable`) — same rule as
`apps/llm/scope_resolver.py`.

**What does not change.** No agent writes more or differently. The Schema Narrator still writes
`ai_description`, never `description`; the readiness gate (see
[`DATASOURCE_DOCUMENTATION.md`](./DATASOURCE_DOCUMENTATION.md)) is **unchanged** — adding a document
neither makes a table `ready` nor blocks it. The module improves the *quality of proposals*, not the
decision rules.

---

## 8. API

| Method & path | Role |
|---|---|
| `GET, POST /api/v1/datasources/{id}/documents/` | List / upload (multipart) |
| `POST /api/v1/datasources/{id}/documents/from-url/` | Ingest a URL |
| `POST /api/v1/datasources/{id}/documents/from-text/` | Ingest pasted text |
| `GET, PATCH, DELETE /api/v1/ds-documents/{id}/` | Detail (sections included), rename, delete |
| `POST /api/v1/ds-documents/{id}/reanalyze/` | Re-run the analyst; `{"refetch": true}` re-reads the source first (forced ingestion + analysis) |
| `GET /api/v1/ds-documents/{id}/insights/` | The document's insights |
| `GET /api/v1/tables/{id}/doc-insights/` | Insights attached to a table — feeds the table detail panel |
| `PATCH, DELETE /api/v1/doc-insights/{id}/` | Accept / Edit / Reject (status, wording and classification are a normal PATCH; `evidence` is read-only) / delete |
| `GET /api/v1/query-execs/{id}/related-knowledge/` | (`apps.sqldev`) The insights the worksheet's next SQL Dev prompt will carry |

The path is `ds-documents/` rather than `documents/` because `apps.kpis` already owns `/documents/{id}/`.

**Permissions** — `HasModulePermission(Module.DATASOURCES)` for documents (uploading, ingesting a URL or
text, and re-analyzing require the `run` action; renaming is an edit) and
`HasModulePermission(Module.CATALOG)` for insights. See
[`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

---

## 9. Celery tasks (`apps/knowledge/tasks.py`)

| Task | Nature |
|---|---|
| `ingest_document(document_id, force=False, then_analyze=True)` | Deterministic — stages A + B, then chains into `analyze_document` when extraction succeeded |
| `analyze_document(document_id)` | Agent — stage C |

Chaining lives in the task so the two halves cannot drift apart. As everywhere else, a task always
leaves the document in a terminal state (`analyzed`/`failed`), never stuck in `analyzing` — even on an
unexpected exception.

---

## 10. Frontend

**Documentation panel** of the Datasource Dashboard in the Catalog Explorer
(`catalog/documentation-panel.tsx`, rendered by `catalog/datasource-dashboard-tab.tsx`):

- multi-file upload, a URL field and a "Paste text" area;
- a sortable document table: title (with the AI summary), type, status, usage tags, insight count
  (`12 · 3 to review`), and actions (Re-analyze — which re-fetches URL documents — and Delete);
- client polling every 2.5 s while a document is still being processed.

**Document drawer** (`catalog/document-drawer.tsx`): the document's insights grouped by target (table,
`table.column`, or "Whole datasource"), each with its verbatim quote and page reference, an unrecognized
target flagged as such, and Accept / Edit / Reject per insight. A document with no insights shows that
this can be a legitimate result.

**Table detail** (`catalog/table-detail-tab.tsx`): "N documented insights from client documentation" —
the same insights the Schema Narrator was given, so a reviewer can see what shaped the description.

**SQL Dev**: a **Related knowledge** section in the worksheet's context rail
(`sqldev/context-rail.tsx`, `sqldev/related-knowledge-panel.tsx`) lists the documented rules the next
prompt will carry — the user can see what entered the prompt without reading code.

---

## 11. Documentation Management — two blocks

Each block = a collector + an HTML branch + a DOCX writer
([`DOCUMENTATION_MANAGEMENT.md`](./DOCUMENTATION_MANAGEMENT.md) §3); collectors in
`apps/documentation/collectors/knowledge.py`.

| `block_type` | Content | Source |
|---|---|---|
| `datasource_documents` | Inventory of the source documentation: title, type, origin (file/URL/text), date, AI summary, usage tags. Shows the reader the material the analysis was built on | `DsDocument` |
| `doc_insights` | Glossary and business rules: **`accepted` insights only**, grouped by `kind`, with verbatim quote and source document (capped at 200, remainder announced) | `DocInsight` |

`doc_insights` exposes only accepted insights: a client deliverable is not the place to publish an
unreviewed LLM hypothesis. It is the same traceability argument as the `kpi_lineage` block.

---

## 12. LLM client — vision support

`generate_structured` (`apps/llm/client.py`) accepts an optional `images` parameter:

```python
generate_structured(..., images=[{"media_type": "image/png", "data": <base64>}])
```

When `images` is non-empty, the user message `content` becomes a list of blocks:

- **Claude** — `{"type": "image", "source": {"type": "base64", "media_type": …, "data": …}}` followed by
  the text block;
- **OpenAI / Azure OpenAI** — `{"type": "image_url", "image_url": {"url": "data:{media_type};base64,{data}"}}`
  followed by the text block. `_call_openai_compatible` covers both.

Constraints: formats `png`/`jpeg`/`webp`/`gif`, at most 5 images per call, non-empty data — validated
before any provider call with an explicit `LLMError`. A model without vision capability fails at the
provider call and is logged like any other failure. `LLMCallLog` records the call like any other; the
logged `prompt` mentions the attached images without embedding the base64 payload.

---

## 13. Tests

`apps/knowledge/tests.py`:

- **Deterministic, no mocks**: extraction per format, sectioning (tables, header repetition on oversized
  tables, no section spanning two pages), `content_hash`, URL guard-rails (private IP refused, non-HTTP
  scheme refused), identifier resolution (case-insensitive on every part, ambiguous → unresolved).
- **Agent, with `generate_structured` mocked** — the **guard-rails** are tested, not the model's
  creativity: quote absent from the text → insight discarded; unknown target → null FK +
  `proposed_target` kept + capped confidence; section id returned as a label → still resolved; no
  `catalog` field modified.
- **Injection**: `insights_block` respects its character budget; ranks accepted before draft; returns
  `""` when there is nothing (existing prompts must not change by a single byte on a datasource without
  documentation — the non-regression test for existing agents); `use_unreviewed_insights = False`
  excludes drafts; an unresolved named target is not treated as datasource-wide.
- **Vision**: `images=` builds the right block format per provider, with SDKs mocked. No test calls a real
  provider.

---

## Known limitation

When the model leaves `target` empty for a fact that actually concerns a table absent from the catalog,
the insight is classified as datasource-wide and appears in every table's prompt. It is labelled
UNVERIFIED with its source, and a reviewer can reject it in one click — but nothing automatically
distinguishes it from a genuine cross-cutting fact.

## Not yet implemented

- **OCR of scanned PDFs** (page-by-page vision transcription) — a PDF without a text layer fails
  explicitly.
- **Crawling** a site or a Confluence space — one URL = one page.
- **Strict-mode toggle in the UI** — `use_unreviewed_insights` is settable through the datasource API
  only.
- **Document drawer sections view** — sections are returned by the API but not shown in the drawer.
- **Manual re-tagging** of a document's usage tags (they are derived and read-only).
- **Feeding `origin_systems`** — documentation of a known ERP could enrich the platform-wide reference,
  not just one datasource.
- **Full-text / semantic search** over documents — injection is targeted by FK; a vector index is only
  justified if FK anchoring proves insufficient.
- **Diff between versions** of a re-uploaded document — `content_hash` detects the change, it does not
  explain it.
