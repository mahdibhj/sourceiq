from rest_framework import serializers

from .models import DocResource, KpiDomain, KpiMetricLineage, ProjectKpi


class KpiDomainSerializer(serializers.ModelSerializer):
    class Meta:
        model = KpiDomain
        fields = ("id", "name", "code", "description")
        read_only_fields = fields


class DocResourceListSerializer(serializers.ModelSerializer):
    uploaded_by_username = serializers.CharField(source="uploaded_by.username", read_only=True)

    class Meta:
        model = DocResource
        fields = (
            "id",
            "project",
            "title",
            "file",
            "file_type",
            "extraction_status",
            "extraction_error",
            "uploaded_by_username",
            "uploaded_at",
        )
        read_only_fields = fields


class DocResourceSerializer(serializers.ModelSerializer):
    uploaded_by_username = serializers.CharField(source="uploaded_by.username", read_only=True)

    class Meta:
        model = DocResource
        fields = (
            "id",
            "project",
            "title",
            "file",
            "file_type",
            "extracted_text",
            "extraction_status",
            "extraction_error",
            "uploaded_by_username",
            "uploaded_at",
        )
        read_only_fields = (
            "id",
            "project",
            "file_type",
            "extracted_text",
            "extraction_status",
            "extraction_error",
            "uploaded_by_username",
            "uploaded_at",
        )


class KpiMetricLineageSerializer(serializers.ModelSerializer):
    ds_column_name = serializers.SerializerMethodField()

    class Meta:
        model = KpiMetricLineage
        fields = ("id", "kpi", "ds_column", "ds_column_name", "role", "aggregation", "created_at")
        read_only_fields = ("id", "kpi", "ds_column_name", "created_at")

    def get_ds_column_name(self, obj):
        return f"{obj.ds_column.ds_table.schema_name}.{obj.ds_column.ds_table.table_name}.{obj.ds_column.name}"


class ProjectKpiListSerializer(serializers.ModelSerializer):
    domain_name = serializers.CharField(source="domain.name", read_only=True)
    lineage_count = serializers.IntegerField(source="lineage.count", read_only=True)

    class Meta:
        model = ProjectKpi
        fields = (
            "id",
            "project",
            "domain",
            "domain_name",
            "name",
            "formula",
            "granularity",
            "status",
            "doc_resource",
            "duplicate_of",
            "lineage_count",
            "is_archived",
            "archived_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ProjectKpiSerializer(serializers.ModelSerializer):
    domain_name = serializers.CharField(source="domain.name", read_only=True)
    doc_resource_title = serializers.CharField(source="doc_resource.title", read_only=True, default=None)
    duplicate_of_name = serializers.CharField(source="duplicate_of.name", read_only=True, default=None)
    lineage = KpiMetricLineageSerializer(many=True, read_only=True)

    class Meta:
        model = ProjectKpi
        fields = (
            "id",
            "project",
            "domain",
            "domain_name",
            "doc_resource",
            "doc_resource_title",
            "name",
            "description",
            "formula",
            "granularity",
            "source_excerpt",
            "status",
            "duplicate_of",
            "duplicate_of_name",
            "lineage",
            "is_archived",
            "archived_at",
            "created_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "project",
            "doc_resource",
            "doc_resource_title",
            "domain_name",
            "source_excerpt",
            "duplicate_of",
            "duplicate_of_name",
            "lineage",
            "is_archived",
            "archived_at",
            "created_by",
            "created_at",
            "updated_at",
        )

    def validate_status(self, value):
        if value == ProjectKpi.Status.VALIDATED:
            instance = self.instance
            if not instance or not instance.lineage.exists():
                raise serializers.ValidationError(
                    "A KPI cannot be validated without at least one linked column."
                )
        return value
