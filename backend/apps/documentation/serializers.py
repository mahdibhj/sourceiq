"""Documentation Management — serializers.

Mirrors the kpis conventions: ModelSerializer throughout, a light list
serializer split from the full detail serializer, denormalized read fields via
``source=``, and ``created_by``/``project`` injected in the view (never here) so
they stay in ``read_only_fields``.
"""

from rest_framework import serializers

from .models import DocExport, DocSection, DocTemplate, DocTheme, Document


class DocThemeSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocTheme
        fields = (
            "id",
            "project",
            "name",
            "code",
            "primary_color",
            "accent_color",
            "text_color",
            "font_family_headings",
            "font_family_body",
            "logo",
            "cover_style",
            "page_format",
            "is_builtin",
            "created_at",
        )
        read_only_fields = fields


class DocTemplateSerializer(serializers.ModelSerializer):
    section_count = serializers.SerializerMethodField()

    class Meta:
        model = DocTemplate
        fields = (
            "id",
            "project",
            "name",
            "code",
            "description",
            "audience",
            "structure",
            "section_count",
            "is_builtin",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_section_count(self, obj):
        return len(obj.structure or [])


class DocExportSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocExport
        fields = (
            "id",
            "snapshot",
            "format",
            "status",
            "file_size",
            "error_message",
            "created_at",
            "completed_at",
        )
        read_only_fields = fields


class DocSectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocSection
        fields = (
            "id",
            "document",
            "parent_section",
            "block_type",
            "title",
            "ordinal_position",
            "config",
            "body_markdown",
            "is_included",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "document", "created_at", "updated_at")


class DocumentListSerializer(serializers.ModelSerializer):
    """Light row for the documentation list screen (§14.1)."""

    theme_name = serializers.CharField(source="theme.name", read_only=True)
    template_name = serializers.CharField(source="template.name", read_only=True, default=None)
    current_version = serializers.IntegerField(source="current_snapshot.version", read_only=True, default=None)
    last_built_at = serializers.DateTimeField(source="current_snapshot.built_at", read_only=True, default=None)
    section_count = serializers.IntegerField(source="sections.count", read_only=True)

    class Meta:
        model = Document
        fields = (
            "id",
            "project",
            "title",
            "subtitle",
            "audience",
            "language",
            "status",
            "theme",
            "theme_name",
            "template",
            "template_name",
            "current_version",
            "last_built_at",
            "section_count",
            "is_archived",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class DocumentSerializer(serializers.ModelSerializer):
    """Full document with its resolved sections — used for create and detail.

    ``template``/``theme`` are writable at create; everything derived
    (``project``, ``status``, snapshot, timestamps, ``created_by``) is injected
    in the view and kept read-only. On create the view seeds the sections from
    ``template.structure``.
    """

    sections = DocSectionSerializer(many=True, read_only=True)
    theme_name = serializers.CharField(source="theme.name", read_only=True)
    template_name = serializers.CharField(source="template.name", read_only=True, default=None)
    current_version = serializers.IntegerField(source="current_snapshot.version", read_only=True, default=None)

    class Meta:
        model = Document
        fields = (
            "id",
            "project",
            "title",
            "subtitle",
            "audience",
            "language",
            "status",
            "template",
            "template_name",
            "theme",
            "theme_name",
            "current_snapshot",
            "current_version",
            "is_archived",
            "archived_at",
            "sections",
            "created_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "project",
            "status",
            "template_name",
            "theme_name",
            "current_snapshot",
            "current_version",
            "is_archived",
            "archived_at",
            "sections",
            "created_by",
            "created_at",
            "updated_at",
        )
        # project isn't in the input (injected by the view), so DRF can't run
        # the (project, title) UniqueTogetherValidator — the view catches the
        # IntegrityError and turns it into a field error instead.
        validators = []
