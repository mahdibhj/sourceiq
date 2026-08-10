"""DOCX renderer (spec §6, build item 7): the snapshot **JSON** -> a Word file.

Not the HTML. The PDF is WeasyPrint over the same HTML the browser previews, so
what you see is what you print; Word is a different contract — the point of a
.docx is that the client can *edit* it, which means real Word styles (Heading 1
/ 2 / 3), real tables, and a native field-based table of contents, none of which
survive an HTML-to-Word conversion. So there is one writer per block type here,
reading the same block payloads the HTML template reads (spec §6: "deux
renderers, une seule source de vérité — la parité se teste sur la structure").

Parity rule when editing: every `block_type` branch in
`templates/documentation/document.html` has a branch here, and both fall back to
the same visible placeholder for a block type that isn't implemented yet — a
block must never silently vanish from one format.
"""

from __future__ import annotations

from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

# Word's own built-in table style. Present in python-docx's default template, so
# no theme file to ship.
TABLE_STYLE = "Table Grid"


def _text(value) -> str:
    """Word cells take strings; the JSON carries ints, None and booleans."""
    if value is None or value is False:
        return ""
    if value is True:
        return "✓"
    return str(value)


def _label(labels: dict, key: str, fallback: str = "") -> str:
    return labels.get(key) or fallback or key


def _heading(document, text: str, level: int = 1) -> None:
    if text:
        document.add_heading(text, level=level)


def _table(document, headers: list[str], rows: list[list]) -> None:
    """A real Word table — the reason a .docx is worth rendering separately."""
    table = document.add_table(rows=1, cols=len(headers))
    table.style = TABLE_STYLE
    for cell, header in zip(table.rows[0].cells, headers):
        cell.text = _text(header)
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            cell.text = _text(value)
    document.add_paragraph()


def _definition_list(document, pairs: list[tuple[str, object]]) -> None:
    """The HTML's `<dl>` — rendered as bold term + value on one line rather than
    a two-column table, so it stays editable prose in Word."""
    for term, value in pairs:
        if value in (None, "", False):
            continue
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{term}: ")
        run.bold = True
        paragraph.add_run(_text(value))


def _tiles(document, tiles: list[tuple[str, object]]) -> None:
    """The HTML's stat tiles. Word has no tile; a compact one-row-per-stat table
    keeps the numbers scannable and the caption attached to its value."""
    _table(document, ["", ""], [[caption, value] for caption, value in tiles])


def _toc_field(document, hint: str) -> None:
    """A native Word TOC field, not a flat list of copied titles — so the client
    gets a real, updatable table of contents (spec §6: "sommaire natif").

    Word computes the entries when the field is updated (it prompts on open, or
    F9); until then it shows `hint`. python-docx has no API for fields, so the
    field runs are built directly in WordprocessingML.
    """
    paragraph = document.add_paragraph()
    run = paragraph.add_run()

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = r'TOC \o "1-3" \h \z \u'
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    placeholder = OxmlElement("w:t")
    placeholder.text = hint
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")

    for element in (begin, instruction, separate, placeholder, end):
        run._r.append(element)


# --- Block writers -------------------------------------------------------
# One per `block_type`, mirroring the HTML template's branches. Signature is
# always (document, block, data, t) so the dispatch table stays flat.

def _write_cover(document, block, data, t):
    title = document.add_paragraph(_text(data.get("title")), style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if data.get("subtitle"):
        subtitle = document.add_paragraph(_text(data["subtitle"]))
        subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in subtitle.runs:
            run.italic = True
            run.font.size = Pt(14)

    meta_parts = [data.get("project_name"), data.get("organization")]
    meta = document.add_paragraph(" · ".join(_text(part) for part in meta_parts if part))
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER

    byline = " · ".join(_text(part) for part in (data.get("audience"), data.get("author")) if part)
    if byline:
        line = document.add_paragraph(byline)
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER

    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _write_toc(document, block, data, t):
    _heading(document, block.get("title") or _label(t, "title.toc", "Contents"), 1)
    _toc_field(document, _label(t, "toc_update_hint", "Right-click and choose “Update field” to build the table of contents."))
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _write_rich_text(document, block, data, t):
    _heading(document, block.get("title"), 1)
    body = block.get("body_markdown") or ""
    if not body.strip():
        document.add_paragraph(_label(t, "rich_text_empty", "—"))
        return
    # The HTML side runs the body through `linebreaks` (paragraphs on blank
    # lines) rather than a Markdown parser, so this matches it exactly.
    for chunk in body.replace("\r\n", "\n").split("\n\n"):
        if chunk.strip():
            document.add_paragraph(chunk.strip())


def _write_page_break(document, block, data, t):
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _write_project_overview(document, block, data, t):
    _heading(document, block.get("title"), 1)
    _definition_list(
        document,
        [
            (_label(t, "organization", "Organization"), data.get("organization")),
            (_label(t, "status", "Status"), data.get("status")),
            (_label(t, "description", "Description"), data.get("description")),
        ],
    )
    members = data.get("members") or []
    if members:
        _table(
            document,
            [_label(t, "member", "Member"), _label(t, "role", "Role")],
            [[m.get("name"), m.get("role")] for m in members],
        )


def _write_datasource_overview(document, block, data, t):
    _heading(document, block.get("title"), 1)
    datasources = data.get("datasources") or []
    if not datasources:
        document.add_paragraph(_label(t, "no_datasources", "—"))
        return
    _table(
        document,
        [
            _label(t, "name", "Name"),
            _label(t, "type", "Type"),
            _label(t, "host_db", "Host / database"),
            _label(t, "status", "Status"),
            _label(t, "tables", "Tables"),
        ],
        [
            [d.get("name"), d.get("db_type"), f"{_text(d.get('host'))} / {_text(d.get('database'))}", d.get("connection_status"), d.get("table_count")]
            for d in datasources
        ],
    )


def _write_catalog_summary(document, block, data, t):
    _heading(document, block.get("title"), 1)
    _tiles(
        document,
        [
            (_label(t, "tables", "Tables"), data.get("table_count")),
            (_label(t, "columns", "Columns"), data.get("column_count")),
            (_label(t, "relations", "Relations"), data.get("relation_count")),
            (_label(t, "total_rows", "Total rows"), data.get("total_rows")),
        ],
    )
    roles = data.get("roles") or []
    if roles:
        _table(
            document,
            [_label(t, "table_role", "Role"), _label(t, "count", "Count")],
            [[r.get("role"), r.get("count")] for r in roles],
        )


def _write_catalog_table_list(document, block, data, t):
    _heading(document, block.get("title"), 1)
    tables = data.get("tables") or []
    if not tables:
        document.add_paragraph(_label(t, "no_tables_in_scope", "—"))
        return
    _table(
        document,
        [
            _label(t, "table", "Table"),
            _label(t, "entity", "Entity"),
            _label(t, "grain", "Grain"),
            _label(t, "role", "Role"),
            _label(t, "freshness", "Freshness"),
            _label(t, "rows", "Rows"),
            _label(t, "doc", "Doc"),
        ],
        [
            [
                row.get("table"),
                row.get("business_entity"),
                row.get("grain"),
                row.get("role"),
                row.get("freshness"),
                row.get("row_count"),
                row.get("documentation_status"),
            ]
            for row in tables
        ],
    )


def _write_catalog_table_detail(document, block, data, t):
    _heading(document, block.get("title"), 1)
    tables = data.get("tables") or []
    if not tables:
        document.add_paragraph(_label(t, "no_tables_in_scope", "—"))
        return
    for row in tables:
        # Heading 2 per table, so each one lands in the native TOC.
        _heading(document, _text(row.get("table")), 2)
        if row.get("description"):
            document.add_paragraph(_text(row["description"]))
        _definition_list(
            document,
            [
                (_label(t, "grain", "Grain"), row.get("grain")),
                (_label(t, "role", "Role"), row.get("role")),
                (_label(t, "entity", "Entity"), row.get("business_entity")),
                (_label(t, "rows", "Rows"), row.get("row_count")),
            ],
        )
        columns = row.get("columns") or []
        if columns:
            _table(
                document,
                [
                    _label(t, "column", "Column"),
                    _label(t, "data_type", "Type"),
                    _label(t, "primary_key_short", "PK"),
                    _label(t, "nullable_short", "Null"),
                    _label(t, "description", "Description"),
                ],
                [
                    [c.get("name"), c.get("data_type"), c.get("is_primary_key"), c.get("is_nullable"), c.get("description")]
                    for c in columns
                ],
            )


def _write_datasource_documents(document, block, data, t):
    _heading(document, block.get("title"), 1)
    documents = data.get("documents") or []
    if not documents:
        document.add_paragraph(_label(t, "no_documents_in_scope", "—"))
        return
    _table(
        document,
        [
            _label(t, "document", "Document"),
            _label(t, "datasource", "Data source"),
            _label(t, "type", "Type"),
            _label(t, "summary", "Summary"),
        ],
        [
            [_text(d.get("title")), _text(d.get("datasource")), _text(d.get("content_type")), _text(d.get("summary"))]
            for d in documents
        ],
    )


def _write_doc_insights(document, block, data, t):
    _heading(document, block.get("title"), 1)
    groups = data.get("groups") or []
    if not groups:
        document.add_paragraph(_label(t, "no_insights_in_scope", "—"))
        return
    for group in groups:
        _heading(document, _text(group.get("kind")), 2)
        _table(
            document,
            [_label(t, "rule", "Rule"), _label(t, "applies_to", "Applies to"), _label(t, "source", "Source")],
            [
                [
                    _text(i.get("statement"))
                    + (f"\n« {_text(i.get('evidence'))} »" if i.get("evidence") else ""),
                    _text(i.get("target")),
                    _text(i.get("source")),
                ]
                for i in (group.get("insights") or [])
            ],
        )


def _write_catalog_relations(document, block, data, t):
    _heading(document, block.get("title"), 1)
    relations = data.get("relations") or []
    if not relations:
        document.add_paragraph(_label(t, "no_relations_in_scope", "—"))
        return
    _table(
        document,
        [
            _label(t, "from", "From"),
            _label(t, "to", "To"),
            _label(t, "type", "Type"),
            _label(t, "role", "Role"),
            _label(t, "validated", "Validated"),
        ],
        [
            [
                f"{_text(r.get('from_table'))}.{_text(r.get('from_column'))}",
                f"{_text(r.get('to_table'))}.{_text(r.get('to_column'))}",
                r.get("relation_type"),
                r.get("role"),
                "✓" if r.get("is_validated") else "—",
            ]
            for r in relations
        ],
    )


def _write_kpi_catalog(document, block, data, t):
    _heading(document, block.get("title"), 1)
    domains = data.get("domains") or []
    if not domains:
        document.add_paragraph(_label(t, "no_kpis_in_scope", "—"))
        return
    for domain in domains:
        _heading(document, _text(domain.get("domain")), 2)
        _table(
            document,
            [
                _label(t, "kpi", "KPI"),
                _label(t, "description", "Description"),
                _label(t, "formula", "Formula"),
                _label(t, "granularity", "Granularity"),
                _label(t, "status", "Status"),
            ],
            [
                [k.get("name"), k.get("description"), k.get("formula"), k.get("granularity"), k.get("status")]
                for k in domain.get("kpis") or []
            ],
        )


def _write_kpi_lineage(document, block, data, t):
    _heading(document, block.get("title"), 1)
    entries = data.get("entries") or []
    if not entries:
        document.add_paragraph(_label(t, "no_lineage_in_scope", "—"))
    for entry in entries:
        _heading(document, _text(entry.get("kpi")), 2)
        _definition_list(
            document,
            [
                (_label(t, "domain", "Domain"), entry.get("domain")),
                (_label(t, "formula", "Formula"), entry.get("formula")),
                (_label(t, "granularity", "Granularity"), entry.get("granularity")),
            ],
        )
        _table(
            document,
            [
                _label(t, "source_column", "Source column"),
                _label(t, "datasource", "Data source"),
                _label(t, "role", "Role"),
                _label(t, "aggregation", "Aggregation"),
            ],
            [[c.get("column"), c.get("datasource"), c.get("role"), c.get("aggregation")] for c in entry.get("columns") or []],
        )

    missing = data.get("missing_lineage") or []
    if missing:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{_label(t, 'validated_kpis_without_lineage', 'Validated KPIs without lineage')}: ")
        run.bold = True
        paragraph.add_run(", ".join(_text(name) for name in missing))


def _write_kpi_source_documents(document, block, data, t):
    _heading(document, block.get("title"), 1)
    documents = data.get("documents") or []
    orphans = data.get("without_document") or []
    if not documents and not orphans:
        document.add_paragraph(_label(t, "no_source_documents", "—"))

    for source in documents:
        _heading(document, _text(source.get("title")), 2)
        _definition_list(
            document,
            [
                (_label(t, "type", "Type"), source.get("file_type")),
                (_label(t, "uploaded", "Uploaded"), source.get("uploaded_at")),
            ],
        )
        _table(
            document,
            [_label(t, "kpi", "KPI"), _label(t, "status", "Status"), _label(t, "source_excerpt", "Source excerpt")],
            [[k.get("kpi"), k.get("status"), k.get("excerpt")] for k in source.get("kpis") or []],
        )

    if orphans:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{_label(t, 'kpis_without_source_document', 'KPIs with no source document')}: ")
        run.bold = True
        paragraph.add_run(", ".join(_text(k.get("kpi")) for k in orphans))


def _write_sql_queries(document, block, data, t):
    _heading(document, block.get("title"), 1)
    queries = data.get("queries") or []
    if not queries:
        document.add_paragraph(_label(t, "no_final_sql", "—"))
        return
    for query in queries:
        _heading(document, f"{_text(query.get('datasource'))} — {_text(query.get('name'))}", 2)
        _definition_list(
            document,
            [
                (_label(t, "dialect", "Dialect"), query.get("dialect")),
                (_label(t, "status", "Status"), query.get("status")),
            ],
        )
        if query.get("prompt"):
            document.add_paragraph(_text(query["prompt"]))
        sql = query.get("source_sql")
        if sql:
            heading = document.add_paragraph()
            heading.add_run(_label(t, "source_sql", "Source SQL")).bold = True
            # "No Spacing" keeps the SQL's own line breaks tight; python-docx's
            # default template ships it, so no style file to add.
            paragraph = document.add_paragraph(_text(sql), style="No Spacing")
            for run in paragraph.runs:
                run.font.name = "Consolas"
                run.font.size = Pt(9)


def _write_data_quality(document, block, data, t):
    _heading(document, block.get("title"), 1)
    _tiles(
        document,
        [
            (_label(t, "empty_tables", "Empty tables"), len(data.get("empty_tables") or [])),
            (
                _label(t, "tables_without_primary_key", "Tables with no primary key"),
                len(data.get("without_primary_key") or []),
            ),
            (_label(t, "mostly_null_columns", "Mostly-null columns"), len(data.get("mostly_null") or [])),
            (_label(t, "not_profiled", "Never profiled"), data.get("not_profiled_count")),
        ],
    )

    mostly_null = data.get("mostly_null") or []
    if mostly_null:
        _table(
            document,
            [_label(t, "column", "Column"), _label(t, "null_percent", "% null")],
            [[row.get("column"), f"{_text(row.get('null_percent'))}%"] for row in mostly_null],
        )

    def _listing(label_key, fallback, names, more_key=None):
        if not names:
            return
        paragraph = document.add_paragraph()
        paragraph.add_run(f"{_label(t, label_key, fallback)}: ").bold = True
        suffix = ""
        more = data.get(more_key) if more_key else 0
        if more:
            suffix = f" +{more} {_label(t, 'more_suffix', 'more')}"
        paragraph.add_run(", ".join(_text(name) for name in names) + suffix)

    _listing("tables_without_primary_key", "Tables with no primary key", data.get("without_primary_key"), "without_primary_key_more")
    _listing("constant_columns", "Constant columns", data.get("constant_columns"), "constant_columns_more")
    _listing("empty_tables", "Empty tables", data.get("empty_tables"))

    if not any(
        (data.get("mostly_null"), data.get("without_primary_key"), data.get("constant_columns"), data.get("empty_tables"))
    ):
        document.add_paragraph(_label(t, "nothing_flagged", "—"))


def _diagram_note(document, t):
    """Word gets the graph, not the picture — python-docx can't embed SVG and
    rasterising would mean adding cairosvg and its system libraries (spec §6's
    V1 decision, still standing). Said out loud in the document rather than
    leaving a reader wondering where the diagram went."""
    paragraph = document.add_paragraph(
        _label(t, "diagram_not_in_word", "The diagram is a picture in the PDF and HTML exports; this table is the same graph.")
    )
    for run in paragraph.runs:
        run.italic = True


def _write_catalog_erd(document, block, data, t):
    _heading(document, block.get("title"), 1)
    edges = data.get("edges") or []
    if not data.get("table_count"):
        document.add_paragraph(_label(t, "no_diagram_data", "—"))
        return
    _diagram_note(document, t)
    _definition_list(document, [(_label(t, "tables_drawn", "Tables drawn"), data.get("table_count"))])
    if edges:
        _table(
            document,
            [_label(t, "from", "From"), _label(t, "to", "To"), _label(t, "type", "Type")],
            [[e.get("from"), e.get("to"), e.get("relation_type")] for e in edges],
        )


def _write_agent_workflows(document, block, data, t):
    _heading(document, block.get("title"), 1)
    workflows = data.get("workflows") or []
    if not workflows:
        document.add_paragraph(_label(t, "no_workflows", "—"))
        return
    _diagram_note(document, t)
    for workflow in workflows:
        _heading(document, _text(workflow.get("name")), 2)
        _definition_list(
            document,
            [
                (_label(t, "status", "Status"), workflow.get("status")),
                (_label(t, "nodes", "Nodes"), workflow.get("node_count")),
            ],
        )
        if workflow.get("description"):
            document.add_paragraph(_text(workflow["description"]))
        steps = workflow.get("steps") or []
        if steps:
            _table(
                document,
                [_label(t, "step", "Step"), _label(t, "type", "Type"), _label(t, "next_steps", "Next")],
                [[s.get("label"), s.get("node_type"), s.get("next")] for s in steps],
            )


def _write_appendix_raw(document, block, data, t):
    _heading(document, block.get("title"), 1)
    datasets = data.get("datasets") or []
    if not datasets:
        document.add_paragraph(_label(t, "no_appendix_data", "—"))
        return
    for dataset in datasets:
        _heading(document, f"{_text(dataset.get('name'))} ({_text(dataset.get('format')).upper()})", 2)
        # Monospace and unspaced: this is a machine payload quoted verbatim, and
        # Word's default paragraph spacing would make it unreadable.
        paragraph = document.add_paragraph(_text(dataset.get("content")), style="No Spacing")
        for run in paragraph.runs:
            run.font.name = "Consolas"
            run.font.size = Pt(8)
        if dataset.get("truncated"):
            note = document.add_paragraph(
                f"+{dataset['truncated']} {_label(t, 'truncated_chars', 'characters omitted')}."
            )
            for run in note.runs:
                run.italic = True


def _write_glossary(document, block, data, t):
    _heading(document, block.get("title"), 1)
    entities = data.get("business_entities") or []
    domains = data.get("domains") or []
    if not entities and not domains:
        document.add_paragraph(_label(t, "glossary_empty", "—"))
        return
    if entities:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{_label(t, 'business_entities', 'Business entities')}: ")
        run.bold = True
        paragraph.add_run(", ".join(_text(e) for e in entities))
    _definition_list(document, [(_text(d.get("name")), d.get("description")) for d in domains])


def _write_coverage_report(document, block, data, t):
    _heading(document, block.get("title"), 1)
    score = data.get("score") or {}
    columns = data.get("columns") or {}
    relations = data.get("relations") or {}
    _tiles(
        document,
        [
            (_label(t, "documented", "Documented"), f"{_text(score.get('percent'))}%"),
            (
                _label(t, "tables_ready", "Tables ready"),
                f"{_text(score.get('tables_documented'))}/{_text(score.get('tables_total'))}",
            ),
            (_label(t, "columns_without_description", "Columns without description"), columns.get("missing_description")),
            (_label(t, "unvalidated_relations", "Unvalidated relations"), relations.get("unvalidated")),
        ],
    )

    tables = data.get("tables") or {}
    missing_grain = tables.get("missing_grain") or []
    if missing_grain:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{_label(t, 'missing_grain', 'Missing grain')}: ")
        run.bold = True
        suffix = ""
        if tables.get("missing_grain_more"):
            suffix = f" +{tables['missing_grain_more']} {_label(t, 'more_suffix', 'more')}"
        paragraph.add_run(", ".join(_text(name) for name in missing_grain) + suffix)

    kpis = data.get("kpis") or {}
    without_lineage = kpis.get("validated_without_lineage") or []
    if without_lineage:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(f"{_label(t, 'validated_kpis_without_lineage', 'Validated KPIs without lineage')}: ")
        run.bold = True
        paragraph.add_run(", ".join(_text(k) for k in without_lineage))


WRITERS = {
    "cover": _write_cover,
    "toc": _write_toc,
    "rich_text": _write_rich_text,
    "page_break": _write_page_break,
    "project_overview": _write_project_overview,
    "datasource_overview": _write_datasource_overview,
    "catalog_summary": _write_catalog_summary,
    "catalog_table_list": _write_catalog_table_list,
    "catalog_table_detail": _write_catalog_table_detail,
    "catalog_relations": _write_catalog_relations,
    "datasource_documents": _write_datasource_documents,
    "doc_insights": _write_doc_insights,
    "kpi_catalog": _write_kpi_catalog,
    "kpi_lineage": _write_kpi_lineage,
    "kpi_source_documents": _write_kpi_source_documents,
    "sql_queries": _write_sql_queries,
    "data_quality": _write_data_quality,
    "catalog_erd": _write_catalog_erd,
    "agent_workflows": _write_agent_workflows,
    "appendix_raw": _write_appendix_raw,
    "glossary": _write_glossary,
    "coverage_report": _write_coverage_report,
}


def _write_placeholder(document, block, data, t):
    """Same visible placeholder the HTML template renders for a block type whose
    writer doesn't exist yet — a block never silently disappears from the Word
    file just because this format is behind."""
    _heading(document, block.get("title"), 1)
    document.add_paragraph(f"{_label(t, 'placeholder_block', 'Block not rendered yet')} ({block.get('block_type')})")


def render_docx(content: dict) -> bytes:
    """Snapshot ``content`` JSON -> .docx bytes, ready for `DocExport.file`."""
    from io import BytesIO

    labels = content.get("labels") or {}
    document = DocxDocument()

    document_meta = content.get("document") or {}
    core = document.core_properties
    core.title = _text(document_meta.get("title"))
    core.subject = _text(document_meta.get("subtitle"))

    build_notes = content.get("build_notes") or []
    if build_notes:
        _heading(document, _label(labels, "build_notes", "Build notes"), 2)
        for note in build_notes:
            document.add_paragraph(_text(note), style="List Bullet")

    for block in content.get("blocks") or []:
        writer = WRITERS.get(block.get("block_type"), _write_placeholder)
        writer(document, block, block.get("data") or {}, labels)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
