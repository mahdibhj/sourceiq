from rest_framework import serializers

from apps.catalog.models import DsTable
from apps.datasources.connectors import get_connector

from .models import QueryExec, QueryExecMessage


class QueryExecMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = QueryExecMessage
        fields = ("id", "role", "content", "created_at")
        read_only_fields = fields


class RelevantTableSerializer(serializers.ModelSerializer):
    """Read-only shape for the worksheet's "Relevant tables" panel — just
    enough to identify a table and show why it might matter, not the full
    DsTableSerializer surface (columns, profiling, ...)."""

    description = serializers.SerializerMethodField()

    class Meta:
        model = DsTable
        fields = ("id", "schema_name", "table_name", "documentation_status", "description")
        read_only_fields = fields

    def get_description(self, obj):
        return obj.description or obj.ai_description


class QueryExecListSerializer(serializers.ModelSerializer):
    datasource_name = serializers.CharField(source="datasource.name", read_only=True)

    class Meta:
        model = QueryExec
        fields = (
            "id",
            "project",
            "datasource",
            "datasource_name",
            "table_seq",
            "status",
            "is_archived",
            "archived_at",
            "updated_at",
        )
        read_only_fields = fields


class QueryExecSerializer(serializers.ModelSerializer):
    messages = QueryExecMessageSerializer(many=True, read_only=True)
    datasource_name = serializers.CharField(source="datasource.name", read_only=True)
    # From the datasource's connector, not its db_type: an API datasource's
    # queries are written in DuckDB, whatever its type is called
    # (API_DATASOURCES.md).
    dialect_code = serializers.SerializerMethodField()
    dialect_name = serializers.SerializerMethodField()
    can_finalize = serializers.SerializerMethodField()

    def get_dialect_code(self, obj):
        return get_connector(obj.datasource).dialect.code

    def get_dialect_name(self, obj):
        return get_connector(obj.datasource).dialect.label
    relevant_tables = serializers.PrimaryKeyRelatedField(many=True, queryset=DsTable.objects.all(), required=False)
    relevant_tables_detail = RelevantTableSerializer(source="relevant_tables", many=True, read_only=True)

    class Meta:
        model = QueryExec
        fields = (
            "id",
            "project",
            "datasource",
            "datasource_name",
            "dialect_code",
            "dialect_name",
            # Assigned by the model, never by the client — "Query 3" is the
            # worksheet's name, not something a request gets to renumber.
            "table_seq",
            "llm_provider",
            "prompt",
            "source_sql",
            "status",
            "preview_sample",
            "execution_log",
            "executed_at",
            "can_finalize",
            "relevant_tables",
            "relevant_tables_detail",
            "messages",
            "is_archived",
            "archived_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "project",
            "datasource_name",
            "dialect_code",
            "dialect_name",
            "table_seq",
            "status",
            "preview_sample",
            "execution_log",
            "executed_at",
            "can_finalize",
            "relevant_tables_detail",
            "messages",
            "is_archived",
            "archived_at",
            "created_at",
            "updated_at",
        )

    def get_can_finalize(self, obj):
        return bool(
            obj.source_sql
            and obj.status == QueryExec.Status.GENERATED
            and obj.execution_log == ""
            and obj.last_previewed_sql == obj.source_sql
        )

    def validate_datasource(self, value):
        project = self.instance.project if self.instance else self.context.get("project")
        if value and project and value.project_id != project.id:
            raise serializers.ValidationError("datasource must belong to the same project.")
        return value

    def validate_relevant_tables(self, value):
        datasource = self.instance.datasource if self.instance else None
        bad = [t for t in value if datasource and t.datasource_id != datasource.id]
        if bad:
            raise serializers.ValidationError("relevant_tables must belong to this worksheet's datasource.")
        return value
