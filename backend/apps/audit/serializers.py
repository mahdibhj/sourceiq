from rest_framework import serializers

from .models import AuditEvent


class AuditEventSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.name", default=None, read_only=True)

    class Meta:
        model = AuditEvent
        fields = (
            "id",
            "event",
            "actor_label",
            "project",
            "project_name",
            "target_type",
            "target_label",
            "metadata",
            "ip",
            "created_at",
        )
        read_only_fields = fields
        # `actor` and `organization` are deliberately absent: the caller is
        # already scoped to one organization, and `actor_label` is the snapshot
        # that survives a deleted account — exposing the raw FK would only
        # invite a join the screen does not need.
