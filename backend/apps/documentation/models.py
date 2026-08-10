"""Documentation Management — data model.

Six models, all hung off ``Project`` except the seeded global reference data
(``DocTheme``/``DocTemplate`` with ``project=None``). See
``DOCUMENTATION_MANAGEMENT.md`` (concepts and data model).

Central principle — pointer vs snapshot: a ``Document`` is a *view* over the
project's data that follows its evolution; a ``DocSnapshot`` is a *freeze*. We
never export a Document directly — we build it into a Snapshot, then export the
Snapshot. That is what makes history honest and versioning/diff cheap.

Deliberately NOT modelled (spec §4): no FK from ``DocSection`` to
``DsTable``/``ProjectKpi``/``QueryExec``. A block's scope is a list of ids in
``config`` — like ``WorkflowNode.config``, and for the same reason: a block's
content is a *query*, not a hand-assembled join, and a now-stale id must be
ignored at build time, never fail an integrity constraint.
"""

from django.conf import settings
from django.db import models

from apps.projects.models import Project


def theme_logo_upload_path(instance, filename):
    scope = instance.project_id or "global"
    return f"documents/themes/project_{scope}/{filename}"


def document_export_upload_path(instance, filename):
    return f"documents/project_{instance.snapshot.document.project_id}/{filename}"


class Audience(models.TextChoices):
    EXECUTIVE = "executive", "Executive"
    TECHNICAL = "technical", "Technical"
    MIXED = "mixed", "Mixed"


class BlockType(models.TextChoices):
    """The block catalogue (spec §3). Adding a block = a collector + an HTML
    partial + a DOCX writer — plus one line here. The engine never changes."""

    # Structure
    COVER = "cover", "Cover"
    TOC = "toc", "Table of contents"
    RICH_TEXT = "rich_text", "Rich text"
    PAGE_BREAK = "page_break", "Page break"
    # Project & sources
    PROJECT_OVERVIEW = "project_overview", "Project overview"
    DATASOURCE_OVERVIEW = "datasource_overview", "Datasource overview"
    # Catalog
    CATALOG_SUMMARY = "catalog_summary", "Catalog summary"
    CATALOG_TABLE_LIST = "catalog_table_list", "Catalog table list"
    CATALOG_TABLE_DETAIL = "catalog_table_detail", "Catalog table detail"
    CATALOG_RELATIONS = "catalog_relations", "Catalog relations"
    CATALOG_ERD = "catalog_erd", "Catalog ERD"
    DATA_QUALITY = "data_quality", "Data quality"
    # Client-provided documentation (apps.knowledge, DATASOURCE_KNOWLEDGE.md)
    DATASOURCE_DOCUMENTS = "datasource_documents", "Datasource source documents"
    DOC_INSIGHTS = "doc_insights", "Documented business rules"
    # KPIs
    KPI_CATALOG = "kpi_catalog", "KPI catalog"
    KPI_LINEAGE = "kpi_lineage", "KPI lineage"
    KPI_SOURCE_DOCUMENTS = "kpi_source_documents", "KPI source documents"
    # SQL & agents
    SQL_QUERIES = "sql_queries", "SQL queries"
    AGENT_WORKFLOWS = "agent_workflows", "Agent workflows"
    # Cross-cutting
    GLOSSARY = "glossary", "Glossary"
    COVERAGE_REPORT = "coverage_report", "Coverage report"
    APPENDIX_RAW = "appendix_raw", "Raw appendix"


class DocTheme(models.Model):
    """A reusable look: colours, fonts, cover style, page format. Seeded
    globally (``project=None``, ``is_builtin=True``); clonable per project."""

    class CoverStyle(models.TextChoices):
        MINIMAL = "minimal", "Minimal"
        GRADIENT = "gradient", "Gradient"
        IMAGE = "image", "Image"

    class PageFormat(models.TextChoices):
        A4 = "a4", "A4"
        LETTER = "letter", "Letter"

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, null=True, blank=True, related_name="doc_themes"
    )
    name = models.CharField(max_length=100)
    code = models.SlugField()
    primary_color = models.CharField(max_length=20, default="#1f2937")
    accent_color = models.CharField(max_length=20, default="#2563eb")
    text_color = models.CharField(max_length=20, default="#111827")
    font_family_headings = models.CharField(max_length=100, default="Helvetica, Arial, sans-serif")
    font_family_body = models.CharField(max_length=100, default="Helvetica, Arial, sans-serif")
    logo = models.ImageField(upload_to=theme_logo_upload_path, null=True, blank=True)
    cover_style = models.CharField(max_length=20, choices=CoverStyle.choices, default=CoverStyle.MINIMAL)
    page_format = models.CharField(max_length=10, choices=PageFormat.choices, default=PageFormat.A4)
    is_builtin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("project", "code")
        ordering = ["name"]

    def __str__(self):
        return self.name


class DocTemplate(models.Model):
    """A reusable document structure: which sections, in which order, for which
    audience. Seeded built-in (``project=None``); clonable per project. The
    ``structure`` JSON is an ordered list of ``{block_type, title, config}``."""

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, null=True, blank=True, related_name="doc_templates"
    )
    name = models.CharField(max_length=200)
    code = models.SlugField()
    description = models.TextField(blank=True, default="")
    audience = models.CharField(max_length=20, choices=Audience.choices, default=Audience.MIXED)
    structure = models.JSONField(default=list)
    is_builtin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "code")
        ordering = ["name"]

    def __str__(self):
        return self.name


class Document(models.Model):
    """A living instance the user edits: a title, a template (a starting point,
    not a living link), a theme, a scope, and a list of sections."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        BUILT = "built", "Built"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    class Language(models.TextChoices):
        FR = "fr", "Français"
        EN = "en", "English"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="documents")
    # The template is a starting point that seeds the sections, not a living
    # link — hence SET_NULL, not CASCADE (spec §4).
    template = models.ForeignKey(
        DocTemplate, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    theme = models.ForeignKey(DocTheme, on_delete=models.PROTECT, related_name="documents")
    title = models.CharField(max_length=255)
    subtitle = models.CharField(max_length=255, blank=True, default="")
    audience = models.CharField(max_length=20, choices=Audience.choices, default=Audience.MIXED)
    language = models.CharField(max_length=5, choices=Language.choices, default=Language.FR)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    current_snapshot = models.ForeignKey(
        "DocSnapshot", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Soft-delete, same posture as ProjectKpi/QueryExec (spec §4).
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("project", "title")
        ordering = ["-updated_at"]

    def __str__(self):
        return self.title


class DocSection(models.Model):
    """A content unit. Carries a block type (§3) and a scope config. A block
    *points* to data (a list of ids in ``config``); it never copies it."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="sections")
    # Sub-sections, a single depth only (spec §4).
    parent_section = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="child_sections"
    )
    block_type = models.CharField(max_length=40, choices=BlockType.choices)
    # Blank = the block's default title.
    title = models.CharField(max_length=255, blank=True, default="")
    ordinal_position = models.IntegerField(default=0)
    # Scope (datasource/domain ids) + display options for the block.
    config = models.JSONField(default=dict)
    # Used only by the ``rich_text`` block.
    body_markdown = models.TextField(blank=True, default="")
    # Uncheck instead of deleting.
    is_included = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["ordinal_position", "id"]

    def __str__(self):
        return f"{self.document_id}:{self.block_type}"


class DocSnapshot(models.Model):
    """The frozen resolution of a Document at instant T: every block resolved to
    JSON (``content``) plus the rendered ``html``. Immutable. This is what we
    export, share, and archive. ``title``/``subtitle``/``theme_code`` are copied
    so the snapshot survives deletion of its source theme."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="snapshots")
    version = models.IntegerField()
    content = models.JSONField(default=dict)
    html = models.TextField(blank=True, default="")
    title = models.CharField(max_length=255, blank=True, default="")
    subtitle = models.CharField(max_length=255, blank=True, default="")
    theme_code = models.CharField(max_length=100, blank=True, default="")
    built_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    built_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("document", "version")
        ordering = ["-version"]

    def __str__(self):
        return f"{self.document_id} v{self.version}"


class DocExport(models.Model):
    """A rendered artifact of a snapshot in one format. Exports are always
    produced by Celery; ``status`` is polled by the frontend — the same pattern
    as ``DocResource.extraction_status``."""

    class Format(models.TextChoices):
        PDF = "pdf", "PDF"
        DOCX = "docx", "Word"
        HTML = "html", "HTML"
        MD = "md", "Markdown"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    snapshot = models.ForeignKey(DocSnapshot, on_delete=models.CASCADE, related_name="exports")
    format = models.CharField(max_length=10, choices=Format.choices)
    file = models.FileField(upload_to=document_export_upload_path, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error_message = models.TextField(blank=True, default="")
    file_size = models.IntegerField(null=True, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.snapshot_id}.{self.format} ({self.status})"
