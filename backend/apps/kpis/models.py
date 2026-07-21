from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.catalog.models import DsColumn
from apps.projects.models import Project


def document_upload_path(instance, filename):
    return f"kpi-documents/project_{instance.project_id}/{filename}"


class KpiDomain(models.Model):
    """Platform-wide, not project-scoped — seeded with a starter set (see
    migration 0002) but extensible; see KPI_PROCESSING.md."""

    name = models.CharField(max_length=100)
    code = models.SlugField(unique=True)
    description = models.TextField(blank=True, default="")

    def __str__(self):
        return self.name


class DocResource(models.Model):
    class FileType(models.TextChoices):
        WORD = "word", "Word"
        PDF = "pdf", "PDF"
        EXCEL = "excel", "Excel"

    class ExtractionStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="doc_resources")
    title = models.CharField(max_length=255)
    # Local filesystem storage for now (see docker-compose.yml's ./volumes/media
    # mount, shared between backend and celery so the worker can read what the
    # web process saved). ARCHITECTURE.md specifies Cloudinary; swapping the
    # storage backend later is a config change, not a model change.
    file = models.FileField(upload_to=document_upload_path)
    file_type = models.CharField(max_length=20, choices=FileType.choices)
    extracted_text = models.TextField(null=True, blank=True)
    extraction_status = models.CharField(
        max_length=20, choices=ExtractionStatus.choices, default=ExtractionStatus.PENDING
    )
    # Proposed addition (KPI_PROCESSING.md) — a human-readable reason when
    # extraction fails (e.g. a scanned/image-only PDF with no text layer),
    # instead of a silently empty extracted_text.
    extraction_error = models.TextField(blank=True, default="")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class ProjectKpi(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        VALIDATED = "validated", "Validated"
        REJECTED = "rejected", "Rejected"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="kpis")
    domain = models.ForeignKey(KpiDomain, on_delete=models.PROTECT, related_name="kpis")
    doc_resource = models.ForeignKey(
        DocResource, on_delete=models.SET_NULL, null=True, blank=True, related_name="kpis"
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    formula = models.TextField(null=True, blank=True)
    granularity = models.CharField(max_length=100, null=True, blank=True)
    # Proposed addition (KPI_PROCESSING.md) — the verbatim 1-2 sentence quote
    # the KPI Extractor grounded this candidate in, for one-glance verification.
    source_excerpt = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    # Proposed addition (KPI_PROCESSING.md) — set by the KPI Extractor's dedup
    # check when a new candidate closely matches an existing KPI; surfaced in the
    # review UI as "possible duplicate of X" rather than silently created twice.
    duplicate_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="possible_duplicates"
    )
    # Soft-delete, not a Status value — archiving is orthogonal to the
    # draft/validated/rejected workflow (a validated KPI can be archived
    # without un-validating it) and hides the row from all normal access
    # (lists, coverage checks) while keeping it in the database, unlike
    # Status which is just a display label with no access enforcement.
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Backstop for direct ORM/script writes — the serializer is the primary
        # enforcement point (returns a clean 400), this just stops the same rule
        # from being bypassable outside the HTTP API. See KPI_PROCESSING.md.
        if self.status == self.Status.VALIDATED and self.pk and not self.lineage.exists():
            raise ValidationError({"status": "A KPI cannot be validated without at least one KpiMetricLineage row."})
        super().save(*args, **kwargs)


class KpiMetricLineage(models.Model):
    class Role(models.TextChoices):
        NUMERATOR = "numerator", "Numerator"
        DENOMINATOR = "denominator", "Denominator"
        FILTER = "filter", "Filter"
        GROUPING = "grouping", "Grouping"

    class Aggregation(models.TextChoices):
        SUM = "sum", "Sum"
        AVG = "avg", "Average"
        COUNT = "count", "Count"
        COUNT_DISTINCT = "count_distinct", "Count distinct"
        MIN = "min", "Min"
        MAX = "max", "Max"
        NONE = "none", "None"

    kpi = models.ForeignKey(ProjectKpi, on_delete=models.CASCADE, related_name="lineage")
    ds_column = models.ForeignKey(DsColumn, on_delete=models.CASCADE, related_name="kpi_lineage")
    role = models.CharField(max_length=20, choices=Role.choices)
    aggregation = models.CharField(max_length=20, choices=Aggregation.choices, default=Aggregation.NONE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("kpi", "ds_column", "role")

    def __str__(self):
        return f"{self.kpi} -> {self.ds_column}"
