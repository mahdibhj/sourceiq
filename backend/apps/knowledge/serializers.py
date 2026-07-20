from rest_framework import serializers

from .models import DocInsight, DocSection, DsDocument


class DocInsightSerializer(serializers.ModelSerializer):
    table_name = serializers.SerializerMethodField()
    column_name = serializers.SerializerMethodField()
    document_title = serializers.CharField(source="document.title", read_only=True)
    page_ref = serializers.CharField(source="section.page_ref", read_only=True, default="")

    class Meta:
        model = DocInsight
        fields = (
            "id",
            "document",
            "document_title",
            "section",
            "page_ref",
            "kind",
            "statement",
            "evidence",
            "usage_tags",
            "ds_table",
            "ds_column",
            "table_name",
            "column_name",
            "proposed_target",
            "confidence",
            "status",
            "reviewed_at",
            "created_at",
        )
        # Everything the agent produced is read-only except the three things a
        # reviewer legitimately changes: the wording, its classification, and
        # whether it's accepted. `evidence` in particular stays fixed — it's a
        # quote from a document, not an editable field.
        read_only_fields = (
            "document",
            "section",
            "evidence",
            "ds_table",
            "ds_column",
            "proposed_target",
            "confidence",
            "reviewed_at",
            "created_at",
        )

    def get_table_name(self, obj):
        table = obj.ds_table or (obj.ds_column.ds_table if obj.ds_column_id else None)
        return f"{table.schema_name}.{table.table_name}" if table else ""

    def get_column_name(self, obj):
        return obj.ds_column.name if obj.ds_column_id else ""


class DocSectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocSection
        fields = ("id", "order", "heading", "page_ref", "text", "char_count", "usage_tags")


class DsDocumentListSerializer(serializers.ModelSerializer):
    insight_count = serializers.IntegerField(read_only=True)
    pending_insight_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = DsDocument
        fields = (
            "id",
            "title",
            "source_kind",
            "content_type",
            "url",
            "extraction_status",
            "extraction_error",
            "analysis_status",
            "analysis_error",
            "summary",
            "usage_tags",
            "language",
            "insight_count",
            "pending_insight_count",
            "created_at",
        )


class DsDocumentSerializer(serializers.ModelSerializer):
    sections = DocSectionSerializer(many=True, read_only=True)

    class Meta:
        model = DsDocument
        fields = (
            "id",
            "datasource",
            "title",
            "source_kind",
            "file",
            "url",
            "content_type",
            "extracted_text",
            "extraction_status",
            "extraction_error",
            "analysis_status",
            "analysis_error",
            "summary",
            "usage_tags",
            "language",
            "sections",
            "created_at",
        )
        read_only_fields = (
            "datasource",
            "source_kind",
            "content_type",
            "extracted_text",
            "extraction_status",
            "extraction_error",
            "analysis_status",
            "analysis_error",
            "summary",
            "usage_tags",
            "language",
            "created_at",
        )


class DocumentUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)


class DocumentUrlSerializer(serializers.Serializer):
    url = serializers.URLField(max_length=1000)
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)


class DocumentTextSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=255)
    text = serializers.CharField()
