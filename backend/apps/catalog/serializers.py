from rest_framework import serializers

from .models import DsColumn, DsTable, QualityCheckResult, QualityRule, SqlQueryConfig, TableRelation
from .readiness import compute_checks


class DsColumnSerializer(serializers.ModelSerializer):
    null_percentage = serializers.SerializerMethodField()
    distinct_percentage = serializers.SerializerMethodField()

    class Meta:
        model = DsColumn
        fields = (
            "id",
            "ds_table",
            "name",
            "data_type",
            "ordinal_position",
            "is_nullable",
            "is_primary_key",
            "description",
            "description_source",
            "ai_description",
            "profiling_stats",
            "null_percentage",
            "distinct_percentage",
            "value_domain",
        )
        read_only_fields = (
            "id",
            "ds_table",
            "name",
            "data_type",
            "ordinal_position",
            "is_nullable",
            "is_primary_key",
            "ai_description",
            "profiling_stats",
            "null_percentage",
            "distinct_percentage",
        )

    def get_null_percentage(self, obj):
        row_count = obj.ds_table.row_count
        if not row_count or not obj.profiling_stats:
            return None
        return round(obj.profiling_stats.get("null_count", 0) / row_count * 100, 2)

    def get_distinct_percentage(self, obj):
        row_count = obj.ds_table.row_count
        if not row_count or not obj.profiling_stats:
            return None
        return round(obj.profiling_stats.get("distinct_count", 0) / row_count * 100, 2)


class ApiSourceField(serializers.Field):
    """For a table read from an API, where it comes from: the endpoint, the
    JSON path inside its records ("" for the endpoint's own table) and, for a
    child table, the table it was split from (API_DATASOURCES.md). Null for
    a database table. Lets the tree mark child tables and the detail say what
    feeds a table."""

    def __init__(self, **kwargs):
        super().__init__(source="*", read_only=True, **kwargs)

    def to_representation(self, table):
        binding = getattr(table, "api_binding", None)
        if binding is None:
            return None
        parent = binding.parent.ds_table if binding.parent_id else None
        return {
            "endpoint": binding.endpoint.name,
            "path": binding.endpoint.path,
            "json_path": binding.json_path,
            "parent": f"{parent.schema_name}.{parent.table_name}" if parent is not None else None,
        }


class DsTableListSerializer(serializers.ModelSerializer):
    api_source = ApiSourceField()

    class Meta:
        model = DsTable
        fields = (
            "id",
            "datasource",
            "schema_name",
            "table_name",
            "row_count",
            "is_documented",
            "table_role",
            "documentation_status",
            "api_source",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class DsTableSerializer(serializers.ModelSerializer):
    columns = DsColumnSerializer(many=True, read_only=True)
    readiness = serializers.SerializerMethodField()
    api_source = ApiSourceField()

    class Meta:
        model = DsTable
        fields = (
            "id",
            "datasource",
            "schema_name",
            "table_name",
            "description",
            "description_source",
            "ai_description",
            "row_count",
            "profiling_data",
            "is_documented",
            "grain",
            "business_entity",
            "table_role",
            "freshness",
            "is_append_only",
            "documentation_status",
            "readiness",
            "api_source",
            "columns",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "datasource",
            "schema_name",
            "table_name",
            "ai_description",
            "row_count",
            "profiling_data",
            "documentation_status",
            "readiness",
            "columns",
            "created_at",
            "updated_at",
        )

    def get_readiness(self, obj):
        checks = compute_checks(obj)
        return {
            "status": obj.documentation_status,
            "checks": {k: v for k, v in checks.items() if not k.startswith("_")},
        }


class TableRelationSerializer(serializers.ModelSerializer):
    from_column_name = serializers.CharField(source="from_column.name", read_only=True)
    to_column_name = serializers.CharField(source="to_column.name", read_only=True)
    # A relation touching the currently-open table can have that table on
    # either side (TableRelationsViewSet matches from_column OR to_column) —
    # without the table name, the other side's column name alone is ambiguous.
    from_table_name = serializers.SerializerMethodField()
    to_table_name = serializers.SerializerMethodField()
    # The raw table ids themselves, alongside the names above, for Agents
    # Studio's Catalog Data Filter,
    # which needs to compare against real DsTable ids (a relation only
    # stores from_column/to_column FKs directly; the table itself is one
    # hop further via each column's own ds_table).
    from_table_id = serializers.SerializerMethodField()
    to_table_id = serializers.SerializerMethodField()

    class Meta:
        model = TableRelation
        fields = (
            "id",
            "from_column",
            "from_column_name",
            "from_table_name",
            "from_table_id",
            "to_column",
            "to_column_name",
            "to_table_name",
            "to_table_id",
            "relation_type",
            "source",
            "confidence",
            "is_validated",
            "relationship_role",
            "created_at",
        )
        read_only_fields = ("id", "source", "confidence", "created_at")

    def get_from_table_name(self, obj):
        table = obj.from_column.ds_table
        return f"{table.schema_name}.{table.table_name}"

    def get_to_table_name(self, obj):
        table = obj.to_column.ds_table
        return f"{table.schema_name}.{table.table_name}"

    def get_from_table_id(self, obj):
        return obj.from_column.ds_table_id

    def get_to_table_id(self, obj):
        return obj.to_column.ds_table_id


class SqlQueryConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = SqlQueryConfig
        fields = ("id", "datasource", "name", "purpose", "query_text", "parameters", "is_active", "created_at")
        read_only_fields = ("id", "datasource", "created_at")


class QualityCheckResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = QualityCheckResult
        fields = (
            "id",
            "kind",
            "rule",
            "relation",
            "datasource",
            "status",
            "violating_count",
            "observed_value",
            "sample_values",
            "error_message",
            "executed_sql",
            "duration_ms",
            "checked_at",
        )
        read_only_fields = fields


class QualityRuleSerializer(serializers.ModelSerializer):
    """`ds_table` / `column` are writable on create only (a rule does not move
    to another target — delete it and write a new one). Validation of the
    type-specific `params` against the target and the source dialect lives in
    `quality_checks.validate_rule`. `latest_result` is read from the
    `latest_results` context map the view fills in one query."""

    datasource_id = serializers.IntegerField(source="ds_table.datasource_id", read_only=True)
    datasource_name = serializers.CharField(source="ds_table.datasource.name", read_only=True)
    table_name = serializers.SerializerMethodField()
    column_name = serializers.CharField(source="column.name", read_only=True, default=None)
    created_by_username = serializers.CharField(source="created_by.username", read_only=True, default=None)
    latest_result = serializers.SerializerMethodField()

    class Meta:
        model = QualityRule
        fields = (
            "id",
            "ds_table",
            "column",
            "datasource_id",
            "datasource_name",
            "table_name",
            "column_name",
            "rule_type",
            "params",
            "severity",
            "is_enabled",
            "description",
            "created_by",
            "created_by_username",
            "created_at",
            "updated_at",
            "latest_result",
        )
        read_only_fields = ("id", "created_by", "created_at", "updated_at")

    def get_table_name(self, obj):
        return f"{obj.ds_table.schema_name}.{obj.ds_table.table_name}"

    def get_latest_result(self, obj):
        latest = (self.context.get("latest_results") or {}).get(obj.id)
        return QualityCheckResultSerializer(latest).data if latest else None

    def validate(self, attrs):
        from .quality_checks import RuleValidationError, validate_rule

        instance = self.instance
        if instance is not None:
            for locked in ("ds_table", "column", "rule_type"):
                if locked in attrs and attrs[locked] != getattr(instance, locked):
                    raise serializers.ValidationError({locked: "Can't be changed — create a new rule instead."})
        ds_table = attrs.get("ds_table", getattr(instance, "ds_table", None))
        column = attrs.get("column", getattr(instance, "column", None))
        rule_type = attrs.get("rule_type", getattr(instance, "rule_type", None))
        params = attrs.get("params", getattr(instance, "params", {}))
        project = self.context.get("project")
        if ds_table is None:
            raise serializers.ValidationError({"ds_table": "This field is required."})
        if project is not None and ds_table.datasource.project_id != project.id:
            raise serializers.ValidationError({"ds_table": "Unknown table for this project."})
        try:
            attrs["params"] = validate_rule(rule_type, params, ds_table, column, ds_table.datasource.db_type.code)
        except RuleValidationError as exc:
            raise serializers.ValidationError({exc.field: str(exc)}) from exc
        return attrs
