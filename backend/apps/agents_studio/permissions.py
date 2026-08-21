from django.http import Http404
from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.authz.enums import Action
from apps.authz.resolver import can, project_grid_for_request

from .models import WorkflowDefinition


def HasModulePermissionOrLegacyRead(module):
    """Same gating as apps.authz.permissions.HasModulePermission(module),
    except a read (SAFE_METHODS) against a workflow whose status is
    WorkflowDefinition.Status.LEGACY bypasses the owning org's membership
    check entirely.

    Only WorkflowGraphView uses this — a Legacy agent is a deliberate
    platform-wide default (agents_workspace.views._agent_queryset,
    AgentChatSessionsViewSet.create both already let any project, in any
    org, start a chat session against one), so Agents Workspace's execution
    view (`useWorkflowGraph`) needs to read that workflow's graph from a
    session in a *different* org than the one that owns the row — the
    ordinary check would 404 that read, since it resolves the grid against
    the workflow's own project, not the session's. Writes (PUT — the Studio
    canvas's Save) stay fully org-scoped: only the owning org's managers can
    edit a workflow's graph, Legacy or not, so nothing about marking an agent
    Legacy grants outside editing rights, only outside reading.

    A deliberate, documented exception to organization isolation:
    docs/SECURITY_REVIEW.md S-38.
    """

    class _HasModulePermissionOrLegacyRead(BasePermission):
        _authz_module = module

        def has_permission(self, request, view):
            if not (request.user and request.user.is_authenticated):
                return False
            workflow = view.get_workflow()
            if request.method in SAFE_METHODS and workflow.status == WorkflowDefinition.Status.LEGACY:
                return True
            grid = project_grid_for_request(request, workflow.project)
            if grid is None or not can(grid, module, Action.VIEW):
                raise Http404
            if request.method in SAFE_METHODS:
                return True
            return can(grid, module, Action.EDIT)

    return _HasModulePermissionOrLegacyRead
