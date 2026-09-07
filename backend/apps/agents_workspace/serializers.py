from rest_framework import serializers

from apps.agents_studio.models import WorkflowDefinition
from apps.datasources.models import DataSource

from .models import AgentChatAttachment, AgentChatMessage, AgentChatSession


class AgentListItemSerializer(serializers.ModelSerializer):
    """One selectable "Agent" in the workspace's Agent dropdown — see
    views._agent_queryset for the eligibility filter (active status, a
    Prompt trigger whose Type is Explore Data Source)."""

    class Meta:
        model = WorkflowDefinition
        fields = ("id", "name", "description")
        read_only_fields = fields


class AgentChatAttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentChatAttachment
        fields = ("id", "file", "original_filename", "uploaded_at")
        read_only_fields = fields


class AgentChatMessageSerializer(serializers.ModelSerializer):
    attachments = AgentChatAttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = AgentChatMessage
        fields = ("id", "role", "content", "status", "current_step", "pending_interrupt", "created_at", "attachments")
        read_only_fields = fields


class AgentChatSessionListSerializer(serializers.ModelSerializer):
    workflow_name = serializers.CharField(source="workflow.name", read_only=True)
    datasource_name = serializers.CharField(source="datasource.name", read_only=True)

    class Meta:
        model = AgentChatSession
        fields = ("id", "workflow", "workflow_name", "datasource", "datasource_name", "created_at", "updated_at")
        read_only_fields = fields


class AgentChatSessionDetailSerializer(AgentChatSessionListSerializer):
    messages = AgentChatMessageSerializer(many=True, read_only=True)

    class Meta(AgentChatSessionListSerializer.Meta):
        fields = AgentChatSessionListSerializer.Meta.fields + ("messages",)


class AgentChatSessionCreateSerializer(serializers.Serializer):
    """Input shape for starting a new chat — `workflow`/`datasource`
    project-membership and "is this actually a valid Agent" checks happen in
    the view (AgentChatSessionsViewSet.create), not here, since both need the
    request's project instance to check against."""

    workflow = serializers.PrimaryKeyRelatedField(queryset=WorkflowDefinition.objects.all())
    datasource = serializers.PrimaryKeyRelatedField(queryset=DataSource.objects.all())
