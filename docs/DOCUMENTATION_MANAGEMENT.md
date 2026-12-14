# Documentation Management

> Django app: `apps.documentation` · Frontend route: `/orgs/{slug}/projects/{id}/documentation`
> Related: [`ARCHITECTURE.md`](./ARCHITECTURE.md), [`backend/BACKEND_ARCHITECTURE.md`](./backend/BACKEND_ARCHITECTURE.md),
> [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md), [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).
>
> Not to be confused with `apps.knowledge` ([`DATASOURCE_KNOWLEDGE.md`](./DATASOURCE_KNOWLEDGE.md)), which
> ingests documentation *provided by the client* about their databases. This module *produces* the
> project's deliverable. The two meet only in the `datasource_documents` and `doc_insights` blocks.

All 22 block types have a collector, an HTML rendering and a DOCX writer. PDF (WeasyPrint) and Word
(python-docx) exports are operational, as is a standalone HTML export through the API. Diagrams are
deterministic SVG. Items that are not built are listed at the end of this document.

---

## 1. Purpose

SourceIQ produces, spread across several apps, all the material of a data-source documentation
deliverable: table and column descriptions, grain, business roles, relations, profiling, data quality,
client-provided documentation, KPIs and their lineage, final SQL. Without this module, that material
is only viewable screen by screen, inside the application, by an authenticated user. The only other
export is raw JSON (`catalog/services.py::build_catalog_export`) — a machine format, not a deliverable.

**Documentation Management turns a project's state into a presentable document**: composed, styled,
versioned, and exportable to PDF and Word. It makes the platform's work *transferable* — to a business
sponsor, or to the data team taking over the run.

Design choices:

| Question | Choice |
|---|---|
| Content scope | Everything: catalog, quality, client documentation, KPIs, SQL worksheets, agent workflows |
| Audience | Both executive and technical, via templates (Executive Summary vs Technical Reference) |
| Narrative content | **Pure assembly of existing data.** The module makes no LLM call |
| Rendering source | **HTML/CSS is the source of truth** → browser preview + PDF (WeasyPrint); DOCX is a parallel renderer |

The third point matters: descriptions are *already* written by the AI agents (`ai_description`,
`description`) and validated by a human. The module regenerates nothing — it **composes**. That makes
it deterministic, instant, free and testable.

---

## 2. Concepts

Four objects, and one principle linking them.

- **Template** — a reusable document structure: which sections, in which order, for which audience.
  Built-in templates are seeded globally.
- **Document** — an instance: a title, a template, a theme, a language, and a list of sections. This is
  the living object the user edits.
- **Section** — a unit of content. It carries a **block type** (§3) and a scope config ("the tables of
  datasource #4", "the Finance domain"). A block *points* at data; it never copies it.
- **Snapshot** — the frozen resolution of a Document at a point in time: every block resolved to JSON,
  plus the rendered HTML. **Immutable.** It is what gets exported, shared and archived.

> **Central principle — pointer vs snapshot.** A Document is a *view* over the project's data that
> follows its evolution. A Snapshot is a *freeze*. A Document is never exported directly: it is built
> into a Snapshot, and the Snapshot is exported (exporting a document that has never been built builds
> a snapshot first). This keeps history honest ("the documentation delivered on March 12" means
> something) and makes versioning possible at no extra cost.

---

## 3. Block catalog

Each block = a Python **collector** (reads the database, returns a JSON-serializable dict, registered
with `@register(block_type)` in `collectors/registry.py`) + an **HTML branch** in the document template
+ a **DOCX writer** in `renderers/docx.py`. Adding a block means adding those three pieces and one line
in `models.BlockType` — the engine never changes.

### Structure

| `block_type` | Content | Source |
|---|---|---|
| `cover` | Cover page: title, subtitle, logo, project, organization, audience, date, author | `Project`, `DocTheme` |
| `toc` | Auto-numbered table of contents with clickable anchors (HTML + PDF); a native TOC field in Word | computed |
| `rich_text` | **Free Markdown text written by a human.** Introduction, context, recommendations, conclusion | entered |
| `page_break` | Explicit page break | — |

### Project & sources

| `block_type` | Content | Source |
|---|---|---|
| `project_overview` | Organization, status, members and roles, dates | `projects` |
| `datasource_overview` | Datasource table: database type, host/database (secrets never included), connection status, table count, last sync, description | `datasources`, `catalog` |

### Catalog

| `block_type` | Content | Source |
|---|---|---|
| `catalog_summary` | Key figures: tables/columns/relations, total volume, breakdown by `table_role` | `catalog` |
| `catalog_table_list` | Summary table: table, business entity, grain, role, freshness, row count, documentation status | `DsTable` |
| `catalog_table_detail` | **One sheet per table**: description, grain, role, append-only; then the column table (name, type, PK, nullable, description) and profiling (% null, distinct, min/max). Capped at 150 tables by default (`config.limit` overrides) | `DsTable` + `DsColumn` |
| `catalog_relations` | Detected relations: source → target, cardinality, role, confidence, human-validated or not | `TableRelation` |
| `catalog_erd` | **ERD diagram** of tables and relations (SVG, §6.1), capped at 40 tables | `catalog` |
| `data_quality` | Aggregated profiling findings (§6.3) — same findings as the Quality & Integrity screen | `apps/catalog/quality.py` |

### Client-provided documentation

| `block_type` | Content | Source |
|---|---|---|
| `datasource_documents` | Inventory of the documentation supplied by the client: title, source (file/URL/text), type, AI summary, usage tags, date. Shows the reader the material the analysis was built on | `knowledge.DsDocument` |
| `doc_insights` | Glossary and business rules: **accepted insights only**, grouped by kind, with verbatim quote and source document. Capped at 200 entries. A deliverable is not the place to publish an unreviewed LLM hypothesis | `knowledge.DocInsight` |

### KPIs

| `block_type` | Content | Source |
|---|---|---|
| `kpi_catalog` | KPIs grouped by domain: name, description, formula, granularity, status. Archived KPIs are excluded | `ProjectKpi`, `KpiDomain` |
| `kpi_lineage` | For each **validated** KPI: the real columns that compute it, with datasource, role (numerator / denominator / filter / grouping) and aggregation (§6.2) | `KpiMetricLineage` |
| `kpi_source_documents` | Originating business documents, with the verbatim excerpt justifying each KPI | `DocResource`, `source_excerpt` |

### SQL & agents

| `block_type` | Content | Source |
|---|---|---|
| `sql_queries` | Final SQL worksheets, grouped by datasource, with their dialect (§6.3) | `QueryExec` |
| `agent_workflows` | Agents Studio workflows: name, status, description, node count, graph diagram (§6.1). The first 6 get a diagram; the rest are listed without one | `agents_studio` |

### Cross-cutting

| `block_type` | Content | Source |
|---|---|---|
| `glossary` | Automatic glossary: business entities (`business_entity`) and KPI domains, with definitions | `catalog`, `kpis` |
| `coverage_report` | **Completeness of the documentation itself** (§5) — intended for technical templates | computed |
| `appendix_raw` | Raw appendix: the catalog JSON export, for audit (§6.4) | collectors |

**Per-block scope.** Each section carries a `config.scope`: `datasource_ids` and/or `domain_ids` (KPI
domains). Empty = everything. This lets one document cover a single business domain, or a project have
one document per datasource. A scope id that no longer exists is ignored at build time.

**Truncation is never silent.** Whenever a block caps its content, the block says so and the builder
records a **build note** (`DocSnapshot.content["build_notes"]`).

---

## 4. Data model

App `apps.documentation`. Six models, all attached to `Project` except the seeded global reference data.

| Model | Columns |
|---|---|
| **DocTheme** *(seeded global + per-project)* | project (FK → Project, **null = global built-in theme**), name, code (Slug), primary_color / accent_color / text_color (hex), font_family_headings / font_family_body, logo (ImageField, null), cover_style (minimal / gradient / image), page_format (a4 / letter), is_builtin, created_at — *unique_together (project, code)* |
| **DocTemplate** *(seeded global + per-project)* | project (FK → Project, null = built-in), name, code (Slug), description, audience (executive / technical / mixed), structure (JSON — ordered list of `{block_type, title, config}`), is_builtin, created_at, updated_at — *unique_together (project, code)* |
| **Document** | project (FK → Project), template (FK → DocTemplate, null, `SET_NULL` — the template is a starting point, not a living link), theme (FK → DocTheme, `PROTECT`), title, subtitle, audience, language (fr / en, default fr), status (draft / built / published / archived), current_snapshot (FK → DocSnapshot, null, `related_name="+"`), is_archived + archived_at (soft delete, same posture as `ProjectKpi`/`QueryExec`), created_by (FK → User, null), created_at, updated_at — *unique_together (project, title)* |
| **DocSection** | document (FK → Document), parent_section (FK → self, null — one level of sub-sections), block_type (§3), title (blank = the block's default title, in the document's language), ordinal_position, config (JSON — scope + display options), body_markdown (**used only by `rich_text`**), is_included (uncheck instead of deleting), created_at, updated_at |
| **DocSnapshot** | document (FK → Document), version, content (JSON — the fully resolved document), html (the rendering, source of the PDF/HTML exports), title / subtitle / theme_code (copied so the snapshot survives deletion of the theme), built_by (FK → User, null), built_at — *unique_together (document, version)* |
| **DocExport** | snapshot (FK → DocSnapshot), format (pdf / docx / html / md), file (FileField → `documents/project_{id}/`), status (pending / ready / failed), error_message, file_size (null), requested_by (FK → User, null), created_at, completed_at (null) |

**Deliberately not modelled:**
- No FK from `DocSection` to `DsTable`/`ProjectKpi`/`DataSource`. Scope is a list of ids in `config` —
  like `WorkflowNode.config`, and for the same reason: a block's content is a query, not a manual
  assembly, and a stale id must be **ignored at build time**, not fail an integrity constraint.
- No separate ordering model: `ordinal_position` is enough because section order belongs to the
  (shared) document, not to a user. `ProjectUiOrder` remains for *per-user* preferences.

---

## 5. Documentation coverage — the guard-rail

A document generated from a half-documented catalog is an embarrassing deliverable. The module
computes a **completeness score** (`collectors/coverage.py::compute_coverage`), in the spirit of
`catalog/readiness.py`, with the checks readiness does not cover:

- percentage of tables whose `documentation_status` is `ready`;
- tables without a description (neither `description` nor `ai_description`) / without grain / without
  business entity (name lists capped at 100);
- columns without a description;
- detected relations not yet validated by a human;
- validated KPIs without lineage.

Two uses:
1. **A badge in the editor header** — "Coverage 87%", with "34/58 tables documented" on hover. It
   warns; it never blocks building or exporting.
2. **The `coverage_report` block** — the same data, included in technical templates: telling the reader
   honestly what is not documented beats letting them discover it.

---

## 6. Rendering architecture

```
Document + Sections
        │  builder.py — calls each collector, in order
        ▼
   Snapshot.content (JSON)          ← single, frozen source of truth
        │
        ├── renderers/html.py   (Django Template Language + theme CSS)  →  Snapshot.html
        │        │
        │        ├── browser preview   (iframe srcdoc)
        │        ├── renderers/pdf.py  (WeasyPrint: html → pdf)
        │        └── standalone HTML export
        │
        └── renderers/docx.py   (python-docx, one writer per block_type, from the JSON)
```

**Why HTML is the central format.** The HTML is both the preview and the PDF input — so **what the user sees on
screen is the PDF**, without maintaining two layouts. WeasyPrint understands `@page`, headers/footers,
page numbering, page breaks and internal anchors: the PDF's table of contents is clickable for free.

**Word is rendered from the snapshot JSON, not from its HTML.** A Word file must be *editable* by its
recipient: real Word styles (`Title`, `Heading 1/2/3`, `Table Grid`), real tables and a native table of
contents — none of which survives an HTML → Word conversion. There is one writer per `block_type`,
mirroring the branches of the HTML template. Parity is tested structurally
(`test_every_html_block_branch_has_a_docx_writer`): every block type the HTML template renders has a
writer, and a type without one falls back to the same visible placeholder as the HTML — a block never
disappears silently from one format. A second test
(`test_every_declared_block_type_now_has_a_collector`) fails the suite if a block type is added to the
model without a collector.

**Native Word TOC** — a real Word field (`fldChar` / `instrText TOC \o "1-3" \h \z \u`) built in
WordprocessingML, since python-docx does not expose fields. Word computes the entries when the field is
updated; until then it shows the `toc_update_hint` label, in the document's language.

**Templating** — Django Template Language. No added dependency for HTML.

**Frontend preview** — `<iframe srcDoc={html}>`, HTML served by `GET /doc-documents/{id}/preview/`. An
iframe rather than a React rendering fully isolates the document's CSS from the application's, so no
Tailwind style can pollute (or rescue) the rendering. The preview CSS simulates pages (shadow, margins,
visible page breaks).

**Language** — `apps/documentation/labels.py` holds the French and English label sets
(`labels_for(language)`, English-backed: a key missing in one language renders in English rather than
empty). The builder **freezes the labels into `DocSnapshot.content["labels"]`** — a snapshot is
immutable, so it must re-render identically even after a language change or a label rewording. The
document template contains no hard-coded string. A block's default title is language-dependent
(`labels.default_title`): sections seeded from a template have an **empty** title, rendered in the
document's language; a hand-typed title is never touched. `rich_text` sections seeded by templates
("Introduction", "Context", "Recommendations") are real titles chosen by the template, so they carry a
title per language (`{"fr": ..., "en": ...}`), resolved by `views._template_entry_title` when the
document is created. A test reads the templates in `seeds.py` so a future literal title fails the
suite. **Descriptions stay in their original language** — translating them would require an LLM call,
which this module does not make.

**Build** — synchronous: pure assembly, no network call. **Exports are always Celery**
(`tasks.py::render_export`), with `DocExport.status` polled by the frontend.

### 6.1 Diagrams

`apps/documentation/diagrams.py` generates **deterministic SVG in Python, with no added dependency**. An
SVG is text; this module writes it. WeasyPrint renders it inline, so the PDF shows exactly the preview's
image.

**Determinism.** Nothing reads a clock or a random source: the same data always produces the same
image. Boxes are emitted top-to-bottom, left-to-right rather than in queryset order
(`workflow.nodes.all()` has no ordering guarantee), and edges are sorted, so two builds of an unchanged
graph produce byte-identical SVG.

**User positions are reused as an ordering.** A workflow diagram reads `WorkflowNode.position_x/y`, so
the document reflects the layout chosen on the Agents Studio canvas. The coordinates are treated as an
**order**, not exact positions: `_pack_without_overlap()` groups boxes into horizontal bands (threshold:
one box height), then lays them on a grid with pitch `COLUMN_PITCH`/`ROW_PITCH`, keeping each band's
left-to-right order. A band keeps the column index suggested by the user's `x` when there is room; a
band wider than the canvas **wraps** instead of overprinting. Overlap is impossible by construction.
The block is centred as a whole (not row by row, which would misalign columns). The catalog ERD, which
has no stored layout, is laid out on a grid by datasource. `DiagramOverlapTests` covers 1 to 40 nodes:
zero overlap, nothing out of frame, sufficient canvas height, and identical output regardless of input
order.

**Escaping.** Table and column names come from a client database: they enter the SVG as *data*, never
markup (`xml.sax.saxutils.escape`). That is what makes the template's `|safe` legitimate — and it is
applied only to the `svg` fields produced by this module. Tested.

**Word gets the graph, not the image.** python-docx does not accept SVG, and rasterizing would require
`cairosvg` plus its system libraries in the Docker image. The DOCX therefore renders the same graph as
an **edge table** (source → target → type for the ERD; step → type → next for workflows), preceded by a
sentence pointing to the PDF/HTML exports for the image. A test checks both sides: `<svg` present and
unescaped in HTML, absent in Word, with the same relations present as text.

**Caps** — 40 tables for the ERD, 6 workflow diagrams; whatever is cut is announced.

### 6.2 KPI traceability blocks

`kpi_lineage` brings business → physical traceability into the deliverable: for each **validated** KPI,
the real catalog columns that compute it — qualified column, datasource, role and aggregation. It is
limited to validated KPIs on purpose: the lineage of a draft KPI is not a claim the document should make
on the project's behalf. The backend already requires lineage before a KPI can be validated, so the
"validated without lineage" list should stay empty — it is still computed and reported as a build note
rather than hidden. `kpi_lineage` and `kpi_source_documents` read `config.scope.domain_ids` (empty = all).

### 6.3 SQL and data-quality blocks

**`sql_queries` — only finished work goes out.** It includes worksheets with status `final` that are not
archived; a draft is not a deliverable. They are grouped by datasource (`config.scope.datasource_ids`,
empty = all) and each carries the "Query n" name the SQL Dev tree already gives it (see
[`SQL_DEV.md`](./SQL_DEV.md)); since numbering is per datasource, the datasource name goes with it so a
reader can find the query in the application. Each entry renders the prompt, the SQL and the datasource's
dialect (from its connector). There is no syntax highlighting: the real need in a PDF is for a long query
to **break cleanly across pages** rather than overflow, which the `.code` CSS handles (`white-space:
pre-wrap`, `word-break`, monospace).

**`data_quality` profiles nothing.** It calls `apps/catalog/quality.py::assess_quality` — the same
service as the Quality & Integrity screen (`GET /projects/{id}/quality/`) — which only re-reads what
profiling already stored (`DsTable.row_count`, `DsColumn.profiling_stats`, primary keys). No query runs
against a datasource at build time, which keeps assembly deterministic and instant. It reports: empty
tables, tables without a primary key, mostly-null columns (50% threshold), and constant columns
(`distinct_count == 1`). A table that was **never profiled** is counted separately, not as a healthy
table — absence of measurement is not a good result. Each list is **capped at 25 entries** with the
remainder announced, so a datasource in poor shape does not turn the deliverable into 400 lines of noise
(the service itself does not cap; the printed block does).

### 6.4 Raw appendix

`appendix_raw` embeds the machine exports the platform already produces, so an auditor can check the
narrative against the raw data without asking for a second file:

- `catalog` (default dataset) — the JSON of `catalog.services.build_catalog_export`, one entry per
  datasource (`config.scope.datasource_ids`): exactly the payload the catalog export endpoint serves.

It is **reused, never re-implemented**: an appendix computing its own version of an export would be a
second source of truth, and the first to drift.

**Size is the real constraint.** A full catalog JSON easily weighs hundreds of kilobytes — fine as a
download, absurd in a PDF. Each dataset is capped (20,000 characters by default, overridable with
`config.limit`), and what is cut is announced twice: in the block itself and as a build note, with a
pointer to the full export in the application.

---

## 7. Built-in themes and templates

Defined in `apps/documentation/seeds.py` and seeded by migration `0002_seed_builtin_themes_templates`
(idempotent, `get_or_create` on `(code, project=None)`; an existing row is left untouched).

**Themes:** `sourceiq_default`, `corporate_navy`, `minimal_mono`, `executive_slate`.

**Templates:**

| Code | Audience | Sections |
|---|---|---|
| `executive_summary` | executive | cover · rich_text (Context) · project_overview · datasource_overview · kpi_catalog · rich_text (Recommendations) |
| `technical_reference` | technical | cover · toc · project_overview · datasource_overview · catalog_summary · catalog_table_list · catalog_table_detail · catalog_relations · catalog_erd · data_quality · sql_queries · glossary · coverage_report |
| `data_dictionary` | technical | cover · toc · catalog_table_detail · glossary — the bare data dictionary |
| `kpi_specification` | mixed | cover · toc · rich_text (Introduction) · kpi_catalog · kpi_lineage · kpi_source_documents · glossary |
| `handover` | mixed | all of `technical_reference` + agent_workflows + appendix_raw — the complete handover deliverable |
| `blank` | mixed | cover only |

Creating a document copies the template's `structure` into `DocSection` rows; from then on the sections
belong to the document.

---

## 8. API

Mounted under `/api/v1/` via `apps.documentation.urls`, no DRF router (ViewSets bound explicitly with
`.as_view({...})`). The document resource is namespaced **`doc-documents`** because
`projects/<id>/documents/` and `documents/<id>/` belong to `apps.kpis` (`DocResource`).

| Method | Route | Role |
|---|---|---|
| `GET` `POST` | `/api/v1/projects/{id}/doc-documents/` | List (non-archived) / create from a template (sections seeded from `DocTemplate.structure`) |
| `GET` `PATCH` `DELETE` | `/api/v1/doc-documents/{id}/` | Detail (with sections) / rename, theme, language, status / **permanent delete** (below) |
| `POST` | `/api/v1/doc-documents/{id}/archive/` | Archive (soft delete): hides the document, reversible in the database |
| `POST` | `/api/v1/doc-documents/{id}/duplicate/` | Deep clone (sections included), always in `draft` |
| `GET` `POST` | `/api/v1/doc-documents/{id}/sections/` | Sections / add a block |
| `GET` `PATCH` `DELETE` | `/api/v1/doc-sections/{id}/` | Section detail / config, title, free text, inclusion / delete |
| `PUT` | `/api/v1/doc-documents/{id}/sections/order/` | Bulk reorder: `{order: [ids]}` must list exactly the document's current section ids; applied in one transaction |
| `POST` | `/api/v1/doc-documents/{id}/build/` | Resolves every block → new `DocSnapshot`, increments `version`, updates `current_snapshot` |
| `GET` | `/api/v1/doc-documents/{id}/preview/` | Raw HTML of the current snapshot. `?live=1` renders on the fly without persisting (preview while editing); a never-built document is also rendered live |
| `GET` `POST` | `/api/v1/doc-documents/{id}/exports/` | List with statuses / request an export `{format}` → `202`, rendered by Celery |
| `GET` | `/api/v1/doc-exports/{id}/download/` | `FileResponse` as attachment; `400` while the export is not ready |
| `GET` | `/api/v1/projects/{id}/documentation-coverage/` | Completeness score (§5) |
| `GET` | `/api/v1/projects/{id}/doc-templates/` | Global built-ins + the project's own templates |
| `GET` | `/api/v1/projects/{id}/doc-themes/` | Global built-ins + the project's own themes |

**Permanent delete.** `DELETE` removes the document, its sections, its snapshots **and the files already
exported**. A `FileField` row disappearing by cascade does not delete its file, so the export files are
deleted explicitly, after the transaction commits (best effort: a storage failure never resurrects a
document the user was told is gone). Archive and delete are both offered in the UI; delete requires a
confirmation.

**Export formats.** `pdf`, `docx` and `html` are accepted; `md` exists as a `DocExport.Format` choice but
has no renderer, so it is refused with a `400` at request time rather than failing later inside a task.

**Permissions** — `HasModulePermission(Module.DOCUMENTATION)` on every view, with querysets filtered by
project. Building a snapshot requires the `approve` action (building freezes an official version, so a
reviewer can publish without being able to rewrite a block); requesting an export requires `run`;
listing and previewing require `view`. See [`ROLES_AND_PERMISSIONS.md`](./ROLES_AND_PERMISSIONS.md).

---

## 9. Screens

See also [`frontend/FRONTEND_SCREENS.md`](./frontend/FRONTEND_SCREENS.md). The route group is gated by
`requireProjectModule(params, "documentation")`.

**List — `/orgs/{slug}/projects/{id}/documentation`** (`documentation-explorer.tsx`)
One card per document: title, template, status, version badge and last build date, and actions
(Open, Duplicate, Archive, Delete). Delete opens a confirmation stating that the document, its built
versions and every exported file will be removed permanently, and suggests Archive instead.

**New document dialog** — title, optional subtitle, template (with its section count), theme, and
language (FR/EN). Creates the Document with its sections pre-filled from the template.

**Editor — `/documentation/{documentId}`** (`document-editor.tsx`)

```
┌──────────────────────────────────────────────────────────────────────┐
│ Title  [status] [v3]   Coverage 87%   [FR/EN ▾]  [Export ▾]  [Build] │
├──────────────┬───────────────────────────────┬───────────────────────┤
│ OUTLINE  +Add│  PREVIEW  (iframe, pages)     │  INSPECTOR            │
│              │                               │                       │
│ ☑ Cover      │   ┌───────────────────────┐   │  Type   Table detail  │
│ ☑ Contents   │   │                       │   │  Title  [_________]   │
│ ☑ Context    │   │        page 1         │   │  ☑ Included           │
│ ☑ Project    │   └───────────────────────┘   │  Limit  [___]         │
│ ☑ Tables   ◀ │   ┌───────────────────────┐   │  Scope  ☑ DS 1 ☐ DS 2 │
│ ☐ Relations  │   │        page 2         │   │                       │
└──────────────┴───────────────────────────────┴───────────────────────┘
```

- **Outline** — the section list with drag-to-reorder (sortable rows), an inclusion checkbox per
  section (excluded sections are struck through), and "+ Add", which opens the block palette grouped by
  domain (`lib/documentation/blocks.ts`). Clicking a section scrolls the preview to it.
- **Preview** — the live HTML (`?live=1`) in an iframe, refreshed after each change.
- **Inspector** — the selected block's settings: title, inclusion, a Markdown text area for `rich_text`,
  a `limit` for capped blocks, and the scope checklist (datasources or KPI domains, depending on the
  block), plus section deletion.
- **Language switch** — changes every label the product writes into the document and the default title
  of every section still using one; the live preview re-renders and the next Build freezes it.
- **Export** (`export-panel.tsx`) — offers **PDF** and **Word** (`html` remains available through the
  API). Clicking a format requests the export, shows progress while the existing polling runs, and
  **downloads the file automatically** when Celery finishes (via a Blob). A failed export shows its error
  message instead of waiting forever. Past exports stay in the database; re-exporting is one click.

---

## 10. Risks and how they are handled

| Topic | Handling |
|---|---|
| **WeasyPrint system dependencies** (Pango, Cairo, GDK-PixBuf) — easy in the Linux Docker image, painful on a non-Docker Windows dev machine | The packages are installed in `backend/Dockerfile`; PDF rendering work should be done in Docker. If the library is missing, `renderers/pdf.py` fails with an explicit error, never silently |
| **Rendering runs in the Celery worker**, which is built from the same `./backend` context as the `backend` service but is a separate container | Rebuild **both** `backend` and `celery` after any change in `apps/` (`docker compose build` with no argument is safest). A stale worker answers "Export format 'docx' is not supported yet" even though the code on disk and the tests are fine |
| **Volume** — a 500-table × 40-column catalog in `catalog_table_detail` means hundreds of pages | Blocks carry explicit caps (§3); the builder records what was truncated as build notes. **Never silent truncation** |
| **PDF / DOCX parity** — two renderers inevitably drift | Tests compare *structure* (sections, table rows) from the same snapshot, not pixels. Word is "editable, not identical" by design |
| **Secrets** — a datasource block must never render `password_encrypted` (nor an `ApiConnection` secret) | Collectors use explicit field allow-lists, never `model_to_dict`. `test_secret_never_reaches_a_snapshot` checks no `*_encrypted` field reaches a snapshot. The appendix reuses `DataSourceSerializer`, which keeps `password` write-only; a test checks the appendix content **and** the rendered HTML and Word |
| **Maintenance cost** — each new field elsewhere may deserve a place in a block | Accepted. Collectors are thin and isolated; a missing field is an omission, not an outage |

---

## Not yet implemented

- **Markdown export** (`md`) — the format choice exists, there is no renderer; the API refuses it.
- **Template and theme customization** — the `project` FK on `DocTemplate`/`DocTheme` supports
  per-project copies, but the API only lists them: there is no clone, edit or logo-upload endpoint, and
  no UI for it.
- **Versions screen** — snapshots are stored and versioned, but there is no history screen to browse
  past versions or their exports, and no snapshot-list endpoint.
- **Standalone preview page** — a full-screen, printable page opening the document alone in a new tab.
- **Editor full-screen mode**, and preview → outline scroll synchronization (only outline → preview
  exists).
- **Coverage drill-down** — the badge shows the score and counts; there is no detail panel with deep
  links to the Catalog.
- **Asynchronous build** — build is synchronous; there is no Celery fallback or progress bar for very
  large documents.
- **Diff between versions** — a structural diff of two `DocSnapshot.content` JSON documents (the
  deterministic rendering is designed for it).
- **Public share link** — an opaque, read-only, expiring token to read a document without an account.
- **LLM narrative block** — an `ai_narrative` block drafting an executive summary from the resolved
  snapshot via `apps.llm.client.generate_structured`, frozen into `body_markdown` with accept/edit
  review, never regenerated on display.
- **"Stale documentation" badge** — comparing source `updated_at` values with the snapshot's `built_at`.
- **Document generation from Agents Studio** — a `render_document` node so a workflow can produce a
  deliverable.
- **Export to Confluence / SharePoint** — the standalone HTML is the natural interchange format.
- **SVG → PNG for Word** (`cairosvg`) — Word currently gets edge tables instead of diagram images.
- **SQL syntax highlighting** in the `sql_queries` block.
