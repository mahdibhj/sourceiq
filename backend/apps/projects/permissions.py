from django.http import Http404
from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.authz.enums import Action, Module
from apps.authz.resolver import can, project_grid_for_request
from apps.organizations.models import OrganizationMembership

from .models import UserProjectRole


class ProjectAccessPermission(BasePermission):
    """Reading a project's own row is not "project settings".

    Every module's screen needs the project's name and permission grid
    before it can render anything — the shell fetches `/projects/{id}/` on
    every navigation. Gating that read on `project_settings: view` would lock
    four of the eight recommended roles (`sql_dev`, `analyst`, `ai_engineer`,
    `viewer`) out of every project they are members of, because none of them
    has any business in the settings.

    So: a **read** needs only *some* access to the project, and a **write**
    needs `project_settings: edit`.
    """

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        grid = project_grid_for_request(request, view.get_project())
        if not grid:
            # No access at all — not a member, or a member of the organization
            # with nothing on this project. 404 either way (§D-7).
            raise Http404
        if request.method in SAFE_METHODS:
            return True
        return can(grid, Module.PROJECT_SETTINGS, Action.EDIT)


class IsProjectMember(BasePermission):
    """Any project member — any role, including viewer — may read or write.

    The one gate in the backend that is deliberately *not* expressed as a
    module permission (see apps.authz). It is used for per-user personal
    preferences (ProjectUiOrder) where the row being written is always scoped
    to `request.user` in the view itself, so a low-privilege member can only
    ever affect their own data, never the project's content nor another
    user's preferences. Expressing it as `dashboard: edit` would have narrowed
    it to managers for no security gain.

    Every other write path in the backend goes through
    `apps.authz.permissions.HasModulePermission`; `HasProjectRole` and
    `ProjectPermission`, which used to live here, were removed with the P1
    migration of ROLES_AND_PERMISSIONS.md — two authorization mechanisms
    coexisting is exactly how their rules start to diverge.
    """

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        project = view.get_project()
        is_org_member = OrganizationMembership.objects.filter(
            user=request.user, organization=project.organization
        ).exists()
        if not is_org_member:
            raise Http404
        return UserProjectRole.objects.filter(user=request.user, project=project).exists()
