from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.projects.models import Project

from .models import LLMCallLog, LLMProviderConfig
from .serializers import LLMCallLogSerializer, LLMProviderConfigSerializer

class ProjectScopedMixin:
    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class LLMProviderConfigViewSet(
    ProjectScopedMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = LLMProviderConfigSerializer
    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)
    # API keys are secrets, and `manage` is the verb that reaches secrets
    # (ROLES_AND_PERMISSIONS.md) — an architect may trigger AI actions all
    # day without ever being able to rotate the key that pays for them.
    # `required_write_action`, not `required_action`: reading the list of
    # configured providers stays open to anyone who can see the module (the
    # key itself never leaves the server, the serializer is write_only).
    required_write_action = Action.MANAGE

    def get_queryset(self):
        return LLMProviderConfig.objects.filter(project=self.get_project()).order_by("provider")

    def perform_create(self, serializer):
        serializer.save(project=self.get_project())


class LLMConfigDetailMixin:
    """For the update/delete-by-pk routes, which don't have project_id in the URL."""

    def get_object_queryset(self):
        return LLMProviderConfig.objects.select_related("project")

    def get_config(self):
        if not hasattr(self, "_config"):
            self._config = get_object_or_404(self.get_object_queryset(), pk=self.kwargs["pk"])
        return self._config

    def get_project(self):
        return self.get_config().project

    def get_object(self):
        obj = self.get_config()
        self.check_object_permissions(self.request, obj)
        return obj


class LLMProviderConfigDetailViewSet(
    LLMConfigDetailMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = LLMProviderConfigSerializer
    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)
    # API keys are secrets, and `manage` is the verb that reaches secrets
    # (ROLES_AND_PERMISSIONS.md) — an architect may trigger AI actions all
    # day without ever being able to rotate the key that pays for them.
    # `required_write_action`, not `required_action`: reading the list of
    # configured providers stays open to anyone who can see the module (the
    # key itself never leaves the server, the serializer is write_only).
    required_write_action = Action.MANAGE


class LLMCallLogViewSet(ProjectScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = LLMCallLogSerializer
    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)

    def get_queryset(self):
        qs = LLMCallLog.objects.filter(project=self.get_project()).select_related("triggered_by")
        params = self.request.query_params

        task_name = params.get("task_name")
        if task_name:
            qs = qs.filter(task_name=task_name)

        provider = params.get("provider")
        if provider:
            qs = qs.filter(provider=provider)

        status_param = params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)

        triggered_by = params.get("triggered_by")
        if triggered_by:
            qs = qs.filter(triggered_by_id=triggered_by)

        # Inclusive on both ends — "date_to" means "through the end of that
        # day", not "before midnight of that day", which is what a human
        # picking a date in a date-range filter actually expects.
        date_from = params.get("date_from")
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        date_to = params.get("date_to")
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)

        return qs


class LLMCallLogFilterOptionsView(ProjectScopedMixin, APIView):
    """Distinct task names and users who have triggered at least one logged
    call in this project — the open-ended filter dropdowns (Task, By) need
    real values from the data, unlike Provider/Status which are fixed enums
    already known client-side."""

    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        logs = LLMCallLog.objects.filter(project=project)
        task_names = list(logs.order_by("task_name").values_list("task_name", flat=True).distinct())
        triggered_by = list(
            logs.exclude(triggered_by__isnull=True)
            .order_by("triggered_by__username")
            .values("triggered_by_id", "triggered_by__username")
            .distinct()
        )
        return Response(
            {
                "task_names": task_names,
                "triggered_by": [
                    {"id": row["triggered_by_id"], "username": row["triggered_by__username"]} for row in triggered_by
                ],
            }
        )
