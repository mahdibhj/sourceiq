from rest_framework import serializers

from .models import OriginSystem, OriginSystemColumn, OriginSystemTable


class OriginSystemColumnSerializer(serializers.ModelSerializer):
    class Meta:
        model = OriginSystemColumn
        fields = ("id", "name", "data_type", "description", "ai_description")
        read_only_fields = fields


class OriginSystemTableSerializer(serializers.ModelSerializer):
    column_count = serializers.IntegerField(source="columns.count", read_only=True)

    class Meta:
        model = OriginSystemTable
        fields = (
            "id",
            "schema_name",
            "table_name",
            "description",
            "ai_description",
            "grain",
            "business_entity",
            "table_role",
            "freshness",
            "is_append_only",
            "column_count",
        )
        read_only_fields = fields


class OriginSystemSerializer(serializers.ModelSerializer):
    table_count = serializers.IntegerField(read_only=True)
    # Not the file URL: DRF would build it from the request, which reaches this
    # API from the Next BFF — so the URL would point at http://backend:8000,
    # unreachable from a browser. The client asks the BFF for the bytes instead
    # (OriginSystemLogoView), and only needs to know whether there are any.
    has_logo = serializers.SerializerMethodField()
    source_datasource_name = serializers.CharField(source="source_datasource.name", read_only=True, default=None)
    datasource_count = serializers.SerializerMethodField()

    class Meta:
        model = OriginSystem
        fields = (
            "id",
            "name",
            "slug",
            "description",
            "logo",
            "has_logo",
            "source_datasource",
            "source_datasource_name",
            "version",
            "captured_at",
            "is_active",
            "table_count",
            "datasource_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "slug",
            "has_logo",
            "source_datasource_name",
            # Content and provenance move only through the capture action, never
            # through a plain PATCH — a reference whose version could be edited
            # by hand stops meaning anything.
            "version",
            "captured_at",
            "table_count",
            "datasource_count",
            "created_at",
            "updated_at",
        )

    def get_has_logo(self, obj):
        return bool(obj.logo)

    def get_datasource_count(self, obj):
        """How many datasources across the platform use this reference — what a
        super user needs before editing or retiring one."""
        return obj.datasources.count()
