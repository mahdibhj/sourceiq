from django.conf import settings
from django.db import models

from apps.datasources.models import DataSource


class DsTable(models.Model):
    class TableRole(models.TextChoices):
        TRANSACTION = "transaction", "Transaction"
        EVENT_LOG = "event_log", "Event log"
        SNAPSHOT = "snapshot", "Snapshot"
        REFERENCE = "reference", "Reference"
        BRIDGE = "bridge", "Bridge"
        UNKNOWN = "unknown", "Unknown"

    class Freshness(models.TextChoices):
        REAL_TIME = "real_time", "Real time"
        HOURLY = "hourly", "Hourly"
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"
        STATIC = "static", "Static"
        UNKNOWN = "unknown", "Unknown"

    class DescriptionSource(models.TextChoices):
        GENERATED = "generated", "Generated"
        MANUAL = "manual", "Manual"
        IMPORTED = "imported", "Imported"

    class DocumentationStatus(models.TextChoices):
        NOT_STARTED = "not_started", "Not started"
        DRAFT = "draft", "Draft"
        READY = "ready", "Ready"

    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="tables")
    schema_name = models.CharField(max_length=255)
    table_name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    description_source = models.CharField(
        max_length=20, choices=DescriptionSource.choices, blank=True, default=""
    )
    ai_description = models.TextField(blank=True, default="")
    row_count = models.BigIntegerField(null=True, blank=True)
    profiling_data = models.JSONField(null=True, blank=True)
    is_documented = models.BooleanField(default=False)
    grain = models.TextField(blank=True, default="")
    business_entity = models.CharField(max_length=255, blank=True, default="")
    table_role = models.CharField(max_length=20, choices=TableRole.choices, default=TableRole.UNKNOWN)
    freshness = models.CharField(max_length=20, choices=Freshness.choices, default=Freshness.UNKNOWN)
    is_append_only = models.BooleanField(default=False)
    documentation_status = models.CharField(
        max_length=20, choices=DocumentationStatus.choices, default=DocumentationStatus.NOT_STARTED
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("datasource", "schema_name", "table_name")

    def __str__(self):
        return f"{self.schema_name}.{self.table_name}"

    def save(self, *args, **kwargs):
        from .readiness import compute_readiness

        self.documentation_status = compute_readiness(self)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {"documentation_status"}
        super().save(*args, **kwargs)


class DsColumn(models.Model):
    ds_table = models.ForeignKey(DsTable, on_delete=models.CASCADE, related_name="columns")
    name = models.CharField(max_length=255)
    data_type = models.CharField(max_length=100)
    ordinal_position = models.IntegerField(default=0)
    is_nullable = models.BooleanField(default=True)
    is_primary_key = models.BooleanField(default=False)
    description = models.TextField(blank=True, default="")
    description_source = models.CharField(
        max_length=20, choices=DsTable.DescriptionSource.choices, blank=True, default=""
    )
    ai_description = models.TextField(blank=True, default="")
    profiling_stats = models.JSONField(null=True, blank=True)
    value_domain = models.JSONField(null=True, blank=True)

    class Meta:
        unique_together = ("ds_table", "name")
        ordering = ["ordinal_position"]

    def __str__(self):
        return f"{self.ds_table}.{self.name}"


class TableRelation(models.Model):
    class RelationType(models.TextChoices):
        ONE_TO_MANY = "one_to_many", "One to many"
        MANY_TO_ONE = "many_to_one", "Many to one"
        ONE_TO_ONE = "one_to_one", "One to one"
        MANY_TO_MANY = "many_to_many", "Many to many"

    class Source(models.TextChoices):
        GENERATED = "generated", "Generated"
        MANUAL = "manual", "Manual"
        IMPORTED = "imported", "Imported"

    class RelationshipRole(models.TextChoices):
        FACT_TO_DIMENSION = "fact_to_dimension", "Fact to dimension"
        DIMENSION_HIERARCHY = "dimension_hierarchy", "Dimension hierarchy"
        LOOKUP = "lookup", "Lookup"
        SELF_REFERENCING = "self_referencing", "Self referencing"
        UNKNOWN = "unknown", "Unknown"

    from_column = models.ForeignKey(DsColumn, on_delete=models.CASCADE, related_name="outgoing_relations")
    to_column = models.ForeignKey(DsColumn, on_delete=models.CASCADE, related_name="incoming_relations")
    relation_type = models.CharField(max_length=20, choices=RelationType.choices, default=RelationType.MANY_TO_ONE)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    is_validated = models.BooleanField(default=False)
    relationship_role = models.CharField(
        max_length=25, choices=RelationshipRole.choices, default=RelationshipRole.UNKNOWN
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.from_column} -> {self.to_column}"


class SqlQueryConfig(models.Model):
    class Purpose(models.TextChoices):
        INTROSPECTION = "introspection", "Introspection"
        PROFILING = "profiling", "Profiling"
        DOCUMENTATION = "documentation", "Documentation"

    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="query_configs")
    name = models.CharField(max_length=255)
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    query_text = models.TextField()
    parameters = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class QualityRule(models.Model):
    """A user-declared expectation about a source's data (Data Quality &
    Integrity). Checking it runs one bounded, read-only COUNT query against the
    source (`apps.catalog.quality_checks`) — unlike `quality.assess_quality`,
    which only reads stored profiling."""

    class RuleType(models.TextChoices):
        NOT_NULL = "not_null", "Not null"
        UNIQUE = "unique", "Unique"
        ACCEPTED_VALUES = "accepted_values", "Accepted values"
        RANGE = "range", "Range"
        REGEX = "regex", "Regular expression"
        LIKE = "like", "LIKE pattern"
        ROW_COUNT_MIN = "row_count_min", "Minimum row count"
        CUSTOM_SQL = "custom_sql", "Custom SQL"

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        ERROR = "error", "Error"

    ds_table = models.ForeignKey(DsTable, on_delete=models.CASCADE, related_name="quality_rules")
    # Null for table-level rules (row_count_min, custom_sql).
    column = models.ForeignKey(
        DsColumn, on_delete=models.CASCADE, null=True, blank=True, related_name="quality_rules"
    )
    rule_type = models.CharField(max_length=20, choices=RuleType.choices)
    # Type-specific settings: {"values": [...]}, {"min": .., "max": ..},
    # {"pattern": "..."}, {"min_rows": N}, {"sql": "SELECT COUNT(*) ..."}.
    params = models.JSONField(default=dict, blank=True)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.WARNING)
    is_enabled = models.BooleanField(default=True)
    description = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["ds_table__datasource__name", "ds_table__schema_name", "ds_table__table_name", "id"]

    def __str__(self):
        target = f"{self.ds_table}.{self.column.name}" if self.column_id else str(self.ds_table)
        return f"{self.rule_type} on {target}"


class QualityCheckResult(models.Model):
    """One execution of a check: a `QualityRule`, or the referential-integrity
    (orphan) check of a `TableRelation`. A short history is kept per target
    (`quality_checks.HISTORY_PER_TARGET`); screens read the latest one."""

    class Kind(models.TextChoices):
        RULE = "rule", "Rule"
        REFERENTIAL_INTEGRITY = "referential_integrity", "Referential integrity"

    class Status(models.TextChoices):
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"
        ERROR = "error", "Error"

    kind = models.CharField(max_length=25, choices=Kind.choices)
    rule = models.ForeignKey(
        QualityRule, on_delete=models.CASCADE, null=True, blank=True, related_name="results"
    )
    relation = models.ForeignKey(
        TableRelation, on_delete=models.CASCADE, null=True, blank=True, related_name="integrity_results"
    )
    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="quality_results")
    status = models.CharField(max_length=10, choices=Status.choices)
    violating_count = models.BigIntegerField(null=True, blank=True)
    # What was measured when it isn't a violation count — the table's row
    # count for `row_count_min`.
    observed_value = models.BigIntegerField(null=True, blank=True)
    # A few violating values, only when the datasource's data-exposure policy
    # allows reading values at all (`data_exposure.Policy.collects_values`).
    sample_values = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    executed_sql = models.TextField(blank=True, default="")
    duration_ms = models.IntegerField(null=True, blank=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-checked_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind="rule", rule__isnull=False, relation__isnull=True)
                    | models.Q(kind="referential_integrity", rule__isnull=True, relation__isnull=False)
                ),
                name="catalog_qualityresult_one_target",
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.status} @ {self.checked_at:%Y-%m-%d %H:%M}"
