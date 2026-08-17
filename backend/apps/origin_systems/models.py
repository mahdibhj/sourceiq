"""Origin systems — reusable catalog documentation for a known source system.

The problem this solves: every SAP Business One install has the same `OINV`
table with the same columns meaning the same things, and today each project
documents it from scratch. An **origin system** is that documentation, captured
once from a real datasource by a super user and kept at platform level, so any
project in any organization can assign it to a newly connected datasource and
get its catalogue documented immediately.

Deliberately **global, not tenant-scoped**: the whole point is that a reference
captured while working for one client documents the next client's install of the
same ERP. That also means only a super user may create or update one
(`is_superuser`, the same gate Agents Studio uses for its legacy status) — this
is platform reference data, not project data.

What is stored is **documentation only**: descriptions, grain, business entity,
role, freshness. Never profiling (row counts, null ratios) — those are facts
about one client's data, and carrying them across installs would be stating
someone else's numbers as this client's.
"""

from django.conf import settings
from django.db import models

from apps.catalog.models import DsTable


def origin_system_logo_upload_path(instance, filename):
    return f"origin_systems/{instance.slug}/{filename}"


class OriginSystem(models.Model):
    """A known source system (SAP Business One, Maestro ERP, Dynamics 365…)."""

    name = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(max_length=255, unique=True)
    description = models.TextField(blank=True, default="")
    logo = models.ImageField(upload_to=origin_system_logo_upload_path, null=True, blank=True)
    # Where this reference was captured from, kept for provenance ("this came
    # from the Acme install"). SET_NULL: deleting that datasource must not take
    # the reference with it — the whole point is that it outlives its source.
    source_datasource = models.ForeignKey(
        "datasources.DataSource", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Bumped on every recapture. A datasource records the version it imported,
    # so "your reference has moved on since you imported it" is answerable.
    version = models.PositiveIntegerField(default=1)
    captured_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def table_count(self):
        return self.tables.count()

    def capture_from(self, datasource):
        """Replace this reference's content with `datasource`'s catalogue
        documentation. Replace, not merge: a reference must describe one
        coherent install, and merging two would silently blend them.
        """
        from django.utils import timezone

        self.tables.all().delete()
        for table in DsTable.objects.filter(datasource=datasource).prefetch_related("columns"):
            reference_table = OriginSystemTable.objects.create(
                origin_system=self,
                schema_name=table.schema_name,
                table_name=table.table_name,
                description=table.description,
                ai_description=table.ai_description,
                grain=table.grain,
                business_entity=table.business_entity,
                table_role=table.table_role,
                freshness=table.freshness,
                is_append_only=table.is_append_only,
            )
            OriginSystemColumn.objects.bulk_create(
                [
                    OriginSystemColumn(
                        origin_system_table=reference_table,
                        name=column.name,
                        data_type=column.data_type,
                        description=column.description,
                        ai_description=column.ai_description,
                    )
                    for column in table.columns.all()
                ]
            )
        self.source_datasource = datasource
        self.captured_at = timezone.now()
        self.version = (self.version or 0) + 1
        self.save(update_fields=["source_datasource", "captured_at", "version", "updated_at"])


class OriginSystemTable(models.Model):
    """One table of the reference. Mirrors the documentation fields of
    `catalog.DsTable`, and nothing else."""

    origin_system = models.ForeignKey(OriginSystem, on_delete=models.CASCADE, related_name="tables")
    schema_name = models.CharField(max_length=255)
    table_name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    ai_description = models.TextField(blank=True, default="")
    grain = models.TextField(blank=True, default="")
    business_entity = models.CharField(max_length=255, blank=True, default="")
    table_role = models.CharField(max_length=20, blank=True, default="")
    freshness = models.CharField(max_length=20, blank=True, default="")
    is_append_only = models.BooleanField(default=False)

    class Meta:
        unique_together = ("origin_system", "schema_name", "table_name")
        ordering = ["schema_name", "table_name"]

    def __str__(self):
        return f"{self.schema_name}.{self.table_name}"

    @property
    def documentation(self):
        """The one text a target table should inherit: a human-written
        description if the reference has one, else the AI-drafted one."""
        return self.description or self.ai_description


class OriginSystemColumn(models.Model):
    origin_system_table = models.ForeignKey(OriginSystemTable, on_delete=models.CASCADE, related_name="columns")
    name = models.CharField(max_length=255)
    data_type = models.CharField(max_length=100, blank=True, default="")
    description = models.TextField(blank=True, default="")
    ai_description = models.TextField(blank=True, default="")

    class Meta:
        unique_together = ("origin_system_table", "name")
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def documentation(self):
        return self.description or self.ai_description
