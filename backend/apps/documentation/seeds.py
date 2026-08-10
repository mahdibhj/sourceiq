"""Built-in themes and templates (see docs/DOCUMENTATION_MANAGEMENT.md).

Global reference data (``project=None``, ``is_builtin=True``), clonable per
project. ``seed_builtin`` is written for a ``RunPython`` migration — it only
touches models through ``apps.get_model`` — and is idempotent: rows are keyed on
``(code, project=None)`` and an existing row is left as it is.

Section titles are deliberately **blank**: a blank title renders as the block's
language-aware default (``labels.default_title``), so a document follows its
own language. The only exception is ``rich_text``, whose heading is real content
chosen by the template rather than a block default — those carry a
per-language title (``{"fr": ..., "en": ...}``) that
``views._template_entry_title`` resolves when a document is created.
"""


def _s(block_type, title="", **config):
    return {"block_type": block_type, "title": title, "config": config}


def _heading(fr, en):
    """A rich_text section with a per-language heading."""
    return _s("rich_text", {"fr": fr, "en": en})


# Pure styling, clonable — a project extends this starter set rather than being
# limited by it.
THEMES = [
    {
        "code": "sourceiq_default",
        "name": "SourceIQ Default",
        "primary_color": "#1f2937",
        "accent_color": "#2563eb",
        "text_color": "#111827",
        "cover_style": "minimal",
        "page_format": "a4",
    },
    {
        "code": "corporate_navy",
        "name": "Corporate Navy",
        "primary_color": "#0f172a",
        "accent_color": "#0ea5e9",
        "text_color": "#0f172a",
        "cover_style": "gradient",
        "page_format": "a4",
    },
    {
        "code": "minimal_mono",
        "name": "Minimal Mono",
        "primary_color": "#111827",
        "accent_color": "#4b5563",
        "text_color": "#111827",
        "cover_style": "minimal",
        "page_format": "a4",
    },
    {
        "code": "executive_slate",
        "name": "Executive Slate",
        "primary_color": "#1e293b",
        "accent_color": "#7c3aed",
        "text_color": "#1e293b",
        "cover_style": "gradient",
        "page_format": "letter",
    },
]


_TECHNICAL_REFERENCE = [
    _s("cover"),
    _s("toc"),
    _s("project_overview"),
    _s("datasource_overview"),
    _s("catalog_summary"),
    _s("catalog_table_list"),
    _s("catalog_table_detail"),
    _s("catalog_relations"),
    _s("catalog_erd"),
    _s("data_quality"),
    _s("sql_queries"),
    _s("glossary"),
    _s("coverage_report"),
]


TEMPLATES = [
    {
        "code": "executive_summary",
        "name": "Executive Summary",
        "audience": "executive",
        "description": "A summary for the business sponsor: context, sources, KPIs and recommendations.",
        "structure": [
            _s("cover"),
            _heading("Contexte", "Context"),
            _s("project_overview"),
            _s("datasource_overview"),
            _s("kpi_catalog"),
            _heading("Recommandations", "Recommendations"),
        ],
    },
    {
        "code": "technical_reference",
        "name": "Technical Reference",
        "audience": "technical",
        "description": "The complete technical reference: catalog, relationships, data quality and SQL queries.",
        "structure": _TECHNICAL_REFERENCE,
    },
    {
        "code": "data_dictionary",
        "name": "Data Dictionary",
        "audience": "technical",
        "description": "The bare data dictionary: one sheet per table, plus the glossary.",
        "structure": [
            _s("cover"),
            _s("toc"),
            _s("catalog_table_detail"),
            _s("glossary"),
        ],
    },
    {
        "code": "kpi_specification",
        "name": "KPI Specification",
        "audience": "mixed",
        "description": "The KPI specification: catalog, business-to-physical traceability, source documents.",
        "structure": [
            _s("cover"),
            _s("toc"),
            _heading("Introduction", "Introduction"),
            _s("kpi_catalog"),
            _s("kpi_lineage"),
            _s("kpi_source_documents"),
            _s("glossary"),
        ],
    },
    {
        "code": "handover",
        "name": "Handover",
        "audience": "mixed",
        "description": "The end-of-engagement handover: the full technical reference, plus agent workflows and raw appendices.",
        "structure": _TECHNICAL_REFERENCE + [_s("agent_workflows"), _s("appendix_raw")],
    },
    {
        "code": "blank",
        "name": "Blank",
        "audience": "mixed",
        "description": "A blank document to compose yourself — a cover page only.",
        "structure": [_s("cover")],
    },
]


def seed_builtin(apps, schema_editor):
    """Create the built-in themes and templates. For ``migrations.RunPython``."""
    DocTheme = apps.get_model("documentation", "DocTheme")
    DocTemplate = apps.get_model("documentation", "DocTemplate")

    for theme in THEMES:
        DocTheme.objects.get_or_create(code=theme["code"], project=None, defaults={**theme, "is_builtin": True})

    for template in TEMPLATES:
        DocTemplate.objects.get_or_create(
            code=template["code"], project=None, defaults={**template, "is_builtin": True}
        )


def unseed_builtin(apps, schema_editor):
    """Reverse of ``seed_builtin``."""
    DocTheme = apps.get_model("documentation", "DocTheme")
    DocTemplate = apps.get_model("documentation", "DocTemplate")
    DocTheme.objects.filter(project=None, code__in=[t["code"] for t in THEMES]).delete()
    DocTemplate.objects.filter(project=None, code__in=[t["code"] for t in TEMPLATES]).delete()
