from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction

from apps.catalog.models import DsTable
from apps.datasources.models import DataSource
from apps.llm.models import LLMProviderConfig
from apps.projects.models import Project


class QueryExec(models.Model):
    """A SQL Intelligence worksheet. See SQL_DEV.md for the full process:
    drafted/refined in `datasource`'s native dialect via chat (source_sql),
    proven against real data via a read-only preview, then marked `final`.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        GENERATED = "generated", "Generated"
        FINAL = "final", "Final"
        FAILED = "failed", "Failed"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="query_execs")
    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="query_execs")
    # Curated per-worksheet subset of datasource.tables fed into the chat
    # prompt's catalog summary — AI-seeded on the first turn
    # (agent.suggest_relevant_tables, the same two-pass shape as
    # kpis.lineage_mapper's table filter), then freely human-editable via the
    # worksheet's "Relevant tables" panel. Without this, the catalog summary
    # scaled with every table in the datasource, which is what was blowing
    # past the LLM provider's request size limit on large datasources.
    relevant_tables = models.ManyToManyField(DsTable, blank=True, related_name="relevant_in_query_execs")
    # The worksheet's display name in the tree and tab bar is "Query {table_seq}"
    # (SQL_DEV.md §17) — a per-datasource counter, assigned once at creation and
    # kept for the worksheet's whole life, so archiving Query 2 leaves 1, 3
    # rather than renaming everything below it. Stored rather than derived for
    # exactly that reason: a position computed at render time isn't a name.
    table_seq = models.PositiveIntegerField(default=1, editable=False)
    llm_provider = models.CharField(max_length=20, choices=LLMProviderConfig.Provider.choices, blank=True, default="")
    prompt = models.TextField(blank=True, default="")
    source_sql = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    preview_sample = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    execution_log = models.TextField(blank=True, default="")
    executed_at = models.DateTimeField(null=True, blank=True)
    # Implementation detail behind SQL_DEV.md §5's "never trusted un-run" gate:
    # tracks which source_sql the *last successful* preview actually ran
    # against, so "finalize" can check "no unpreviewed edits sitting on top"
    # without re-running anything itself.
    last_previewed_sql = models.TextField(blank=True, default="")
    # Soft-delete, not a Status value — archiving is orthogonal to the
    # draft/generated/final/failed workflow (a final worksheet can be archived
    # without losing that history) and hides the worksheet from all normal
    # access (tree, chat/preview/finalize, documentation) while keeping it in
    # the database.
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"QueryExec#{self.pk} ({self.status})"

    def next_table_seq(self):
        """The next free "Query n" number among this worksheet's datasource's
        worksheets.

        Counts archived worksheets too — their numbers stay theirs, so that
        unarchiving one can never collide with a number handed out since.
        """
        taken = (
            QueryExec.objects.filter(project_id=self.project_id, datasource_id=self.datasource_id)
            .exclude(pk=self.pk)
            .aggregate(models.Max("table_seq"))["table_seq__max"]
        )
        return (taken or 0) + 1

    def save(self, *args, **kwargs):
        # SQL_DEV.md §5: editing source_sql after final silently reverts status
        # to generated — a query actively being changed can't keep claiming to
        # be finalized.
        renumber = self.pk is None
        if self.pk:
            previous = (
                QueryExec.objects.filter(pk=self.pk).values_list("source_sql", "status", "datasource_id").first()
            )
            if previous and previous[1] == self.Status.FINAL and previous[0] != self.source_sql:
                self.status = self.Status.GENERATED
            # Numbers run per datasource: a worksheet moved to another one
            # takes the next free number there instead of clashing.
            renumber = bool(previous) and previous[2] != self.datasource_id

        if renumber:
            # Serialised per project so two worksheets created at once can't
            # read the same max and both claim it. Contention is a non-issue:
            # this locks only on worksheet creation, and only against others
            # in the same project.
            with transaction.atomic():
                list(Project.objects.select_for_update().filter(pk=self.project_id))
                self.table_seq = self.next_table_seq()
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = {*kwargs["update_fields"], "table_seq"}
                super().save(*args, **kwargs)
            return

        super().save(*args, **kwargs)


class QueryExecMessage(models.Model):
    """Chat history for a QueryExec. The one deliberate exception to "agents
    don't keep conversation history" in this pipeline — see
    DATASOURCE_DOC_AGENTS.md §"Shared foundations" #3.
    """

    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    query_exec = models.ForeignKey(QueryExec, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.role}: {self.content[:40]}"


class SourceRoutine(models.Model):
    """A view, stored procedure or function read from a source's own catalog
    (`Connector.list_routines`) — its definition and what a static reading of
    that definition says it reads, writes and calls (`routine_analysis`).

    The definition is stored as text and analysed, never executed. References
    are kept raw and resolved against the catalog when served
    (`sql_lineage.resolve_references`), so a re-introspection shows up without
    a re-scan. See SQL_DEV.md §18."""

    class Kind(models.TextChoices):
        VIEW = "view", "View"
        PROCEDURE = "procedure", "Stored procedure"
        FUNCTION = "function", "Function"

    datasource = models.ForeignKey(DataSource, on_delete=models.CASCADE, related_name="source_routines")
    schema_name = models.CharField(max_length=255, blank=True, default="")
    name = models.CharField(max_length=255)
    # Identity arguments of a PostgreSQL function — what tells overloads apart.
    # Empty for views and for engines without overloading (SQL Server).
    signature = models.TextField(blank=True, default="")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    definition = models.TextField(blank=True, default="")
    # Raw references as written in the definition (`routine_analysis`).
    tables_read = models.JSONField(default=list, blank=True)
    tables_written = models.JSONField(default=list, blank=True)
    calls = models.JSONField(default=list, blank=True)
    # What the static reading could not see (dynamic SQL, missing definition…).
    warnings = models.JSONField(default=list, blank=True)
    # Views only: `column_lineage.column_lineage` of the definition, computed
    # at scan time against the catalog of that moment (SQL_DEV.md §18).
    # Empty for procedures and functions.
    column_lineage = models.JSONField(default=dict, blank=True)
    fetched_at = models.DateTimeField()

    class Meta:
        ordering = ["schema_name", "name", "signature", "id"]
        indexes = [models.Index(fields=["datasource", "kind"])]

    def __str__(self):
        return f"{self.kind} {self.schema_name}.{self.name}"


class RoutineScan(models.Model):
    """The last request to (re)read a datasource's views and procedures — what
    the Data Lineage page shows next to its "Scan" button."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"

    datasource = models.OneToOneField(DataSource, on_delete=models.CASCADE, related_name="routine_scan")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    error = models.TextField(blank=True, default="")
    routine_count = models.PositiveIntegerField(default=0)
    # The source held more objects than `ROUTINES_ROW_CAP`: the list is partial.
    truncated = models.BooleanField(default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    requested_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"RoutineScan({self.datasource_id}, {self.status})"
