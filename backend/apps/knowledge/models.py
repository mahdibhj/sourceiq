"""Datasource Knowledge — documentation *provided by the client* about their
own database (PDF, Word, Excel, a wiki URL, a screenshot of an ERD), ingested
so the platform's AI agents stop guessing what a table means and start reading
what the client already wrote down.

Not to be confused with `apps.documentation`, which composes the *deliverable*
a project produces. This app is the input side; that one is the output side.

The unit that matters here is `DocInsight`: one atomic, typed fact, carrying a
verbatim quote from the source and a **real foreign key** to the DsTable/
DsColumn it talks about. Storing raw document text and pasting it into prompts
would not scale (an 80-page PDF across six agents) — this codebase has already
hit a provider's prompt-size limit, which is where sqldev/lineage_mapper's
TABLE_TOP_N caps come from. See DATASOURCE_KNOWLEDGE.md.
"""

from django.conf import settings
from django.db import models

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource


def document_upload_path(instance, filename):
    return f"knowledge-documents/datasource_{instance.datasource_id}/{filename}"


class UsageTag(models.TextChoices):
    """Who downstream can use this content. Deliberately a fixed enum shaped
    after the platform's actual consumers rather than free-form labels: every
    value here is branched on by a real agent in DATASOURCE_KNOWLEDGE.md,
    and a tag the LLM invented would be consumed by nobody."""

    CATALOG_DOC = "catalog_doc", "Catalog documentation"
    RELATIONSHIPS = "relationships", "Relationships"
    KPI = "kpi", "KPIs"
    SQL_DEV = "sql_dev", "SQL Dev"
    DELIVERABLE = "deliverable", "Deliverable"
    OTHER = "other", "Other"


USAGE_TAG_VALUES = [choice[0] for choice in UsageTag.choices]


class DsDocument(models.Model):
    """One piece of client-provided documentation attached to a datasource."""

    class SourceKind(models.TextChoices):
        FILE = "file", "File"
        URL = "url", "URL"
        PASTED_TEXT = "pasted_text", "Pasted text"

    class ContentType(models.TextChoices):
        PDF = "pdf", "PDF"
        WORD = "word", "Word"
        EXCEL = "excel", "Excel"
        IMAGE = "image", "Image"
        HTML = "html", "HTML"
        MARKDOWN = "markdown", "Markdown"
        TEXT = "text", "Text"

    class ExtractionStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    class AnalysisStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        EXTRACTING = "extracting", "Extracting"
        ANALYZING = "analyzing", "Analyzing"
        ANALYZED = "analyzed", "Analyzed"
        FAILED = "failed", "Failed"

    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=255)
    source_kind = models.CharField(max_length=20, choices=SourceKind.choices)
    # Same local-filesystem storage as kpis.DocResource — the ./volumes/media
    # mount is shared between the web process and the celery worker, so the
    # worker can read what the upload saved.
    file = models.FileField(upload_to=document_upload_path, null=True, blank=True)
    url = models.URLField(max_length=1000, blank=True, default="")
    content_type = models.CharField(max_length=20, choices=ContentType.choices)
    # SHA-256 of the extracted text. Re-uploading the same file is a no-op
    # rather than a second full (and billed) analysis pass.
    content_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    extracted_text = models.TextField(blank=True, default="")
    extraction_status = models.CharField(
        max_length=20, choices=ExtractionStatus.choices, default=ExtractionStatus.PENDING
    )
    # A human-readable reason, never a silently empty extracted_text — same
    # bar kpis.DocResource.extraction_error already sets.
    extraction_error = models.TextField(blank=True, default="")
    analysis_status = models.CharField(max_length=20, choices=AnalysisStatus.choices, default=AnalysisStatus.PENDING)
    analysis_error = models.TextField(blank=True, default="")
    summary = models.TextField(blank=True, default="")
    # Union of this document's sections' tags — derived, for filtering and
    # display only. Never the thing an agent filters on (that's per-insight).
    usage_tags = models.JSONField(default=list, blank=True)
    language = models.CharField(max_length=10, blank=True, default="")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class DocSection(models.Model):
    """A deterministic slice of a document — the unit the analyst agent reads
    and the anchor a DocInsight's quote points back to."""

    document = models.ForeignKey(DsDocument, on_delete=models.CASCADE, related_name="sections")
    order = models.PositiveIntegerField()
    heading = models.CharField(max_length=500, blank=True, default="")
    # "p. 12", "sheet Invoices", "§3.2" — whatever the source format can honestly
    # say about where this came from.
    page_ref = models.CharField(max_length=50, blank=True, default="")
    text = models.TextField()
    char_count = models.PositiveIntegerField(default=0)
    usage_tags = models.JSONField(default=list, blank=True)

    class Meta:
        unique_together = ("document", "order")
        ordering = ["document_id", "order"]

    def __str__(self):
        return f"{self.document.title} #{self.order}"


class DocInsight(models.Model):
    """One atomic fact extracted from a document.

    `ds_table`/`ds_column` are resolved in Python *after* the LLM answers, by
    matching the name it proposed against the real catalog — never written
    from the model's output directly. A name that doesn't resolve leaves the
    FKs null and keeps `proposed_target`, so the insight surfaces as "target
    not recognised" instead of silently attaching to the wrong table. Same
    structural-guardrail reasoning as every other agent's foreign keys
    (DATASOURCE_DOC_AGENTS.md, Shared foundations #2): prompt instructions can
    be ignored, foreign keys can't.
    """

    class Kind(models.TextChoices):
        GLOSSARY = "glossary", "Glossary term"
        BUSINESS_RULE = "business_rule", "Business rule"
        JOIN_RULE = "join_rule", "Join rule"
        GRAIN = "grain", "Grain"
        CALCULATION = "calculation", "Calculation"
        CONSTRAINT = "constraint", "Constraint"
        QUALITY_CAVEAT = "quality_caveat", "Data quality caveat"
        NAMING_CONVENTION = "naming_convention", "Naming convention"
        KPI_DEFINITION = "kpi_definition", "KPI definition"
        INGESTION_RULE = "ingestion_rule", "Ingestion rule"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    document = models.ForeignKey(DsDocument, on_delete=models.CASCADE, related_name="insights")
    section = models.ForeignKey(DocSection, on_delete=models.SET_NULL, null=True, blank=True, related_name="insights")
    kind = models.CharField(max_length=30, choices=Kind.choices, default=Kind.OTHER)
    statement = models.TextField()
    # Verbatim quote from the source. Checked against the section's real text
    # before the insight is saved — a quote that isn't in the document is the
    # signature of an invention, so the insight is dropped (see analyst.py).
    evidence = models.TextField(blank=True, default="")
    usage_tags = models.JSONField(default=list, blank=True)
    ds_table = models.ForeignKey(
        DsTable, on_delete=models.CASCADE, null=True, blank=True, related_name="doc_insights"
    )
    ds_column = models.ForeignKey(
        DsColumn, on_delete=models.CASCADE, null=True, blank=True, related_name="doc_insights"
    )
    # What the model said the target was, kept even when it doesn't resolve —
    # "the doc mentions a table we haven't introspected" is useful information,
    # not garbage to discard.
    proposed_target = models.CharField(max_length=255, blank=True, default="")
    confidence = models.FloatField(default=0.0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-confidence", "id"]
        indexes = [
            models.Index(fields=["ds_table", "status"]),
            models.Index(fields=["ds_column", "status"]),
        ]

    def __str__(self):
        return f"[{self.kind}] {self.statement[:60]}"
