"""The DRF permission classes that read the grid.

One parameterized class replaces the 122 `HasProjectRole(...)` declarations of
the backend, of which 114 were literally the same line. The verb is derived
from the HTTP method and overridden where the method does not tell the truth —
a POST that triggers an LLM generation is not a POST that renames a row, and
that distinction is the whole value of the chantier (§D-6).

Response codes follow §D-7:

* not a member of the owning organization      → 404 (unchanged convention)
* member, but no `view` on the module          → 404 — the module does not
  exist for this caller, and the structure of the project is not disclosed
* `view` but not the verb being attempted      → 403, explicitly. The caller
  can see the object; lying about its existence would only make the product
  incomprehensible.
"""

from django.core.exceptions import ImproperlyConfigured
from django.http import Http404
from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.audit.models import AuditEvent
from apps.audit.services import record

from .enums import Action
from .resolver import can, organization_grid_for_request, project_grid_for_request


def default_action_for(request):
    return Action.VIEW if request.method in SAFE_METHODS else Action.EDIT


def _required_action(request, view, override):
    """Resolution order, most specific first: explicit argument, per-viewset-action
    map, per-HTTP-method map, view attribute, HTTP method default.

    Two maps rather than one because the two kinds of view need different keys:
    a `ViewSet` names its operations (`create`, `reanalyze`), while a plain
    `APIView` only has methods — and an `APIView` that both assigns (POST, an
    execution) and unassigns (DELETE, an edit) has no other way to say so.
    """
    if override is not None:
        return override
    by_view_action = getattr(view, "required_action_map", None)
    if by_view_action:
        found = by_view_action.get(getattr(view, "action", None))
        if found is not None:
            return found
    by_method = getattr(view, "required_action_by_method", None)
    if by_method:
        found = by_method.get(request.method)
        if found is not None:
            return found
    # `required_write_action` raises the bar for writes while leaving reads at
    # `view`. It exists because the mistake it prevents is easy and silent: a
    # scalar `required_action` also applies to GET, so declaring a view
    # "manage" quietly stops everyone who could merely read it from reading it.
    write_action = getattr(view, "required_write_action", None)
    if write_action is not None and request.method not in SAFE_METHODS:
        return write_action
    return getattr(view, "required_action", None) or default_action_for(request)


def _module_for(view, override):
    module = override or getattr(view, "module", None)
    if module is None:
        # Deny-by-default at the routing level: a view that forgot to declare
        # its module is a configuration error, never an open door. This is
        # what makes the completeness test (docs/SECURITY_REVIEW.md C-05) possible.
        raise ImproperlyConfigured(f"{type(view).__name__} must declare `module` to use HasModulePermission.")
    return module


def _note_break_glass(request, *, project=None, organization=None):
    """A superuser bypasses the grid entirely (resolver step 1). That is a
    legitimate operational need and an event worth one audit row per request —
    once per request, not once per permission check."""
    if not request.user.is_superuser:
        return
    if getattr(request, "_authz_break_glass_recorded", False):
        return
    request._authz_break_glass_recorded = True
    record(
        AuditEvent.Event.SUPERUSER_ACCESS,
        request=request,
        project=project,
        organization=organization,
        metadata={"path": request.path, "method": request.method},
    )


def HasModulePermission(module=None, action=None):
    """Project-scoped. The view must expose `get_project()`, exactly as it had
    to expose it for the `HasProjectRole` it replaces."""

    class _HasModulePermission(BasePermission):
        # Read by the completeness test (SECURITY_REVIEW.md C-05): the module is a closure
        # argument, so without this it would be invisible to introspection.
        _authz_module = module

        def has_permission(self, request, view):
            if not (request.user and request.user.is_authenticated):
                return False

            resolved_module = _module_for(view, module)
            project = view.get_project()
            grid = project_grid_for_request(request, project)
            if grid is None or not can(grid, resolved_module, Action.VIEW):
                raise Http404

            _note_break_glass(request, project=project)

            required = _required_action(request, view, action)
            if not can(grid, resolved_module, required):
                record(
                    AuditEvent.Event.AUTHZ_DENIED,
                    request=request,
                    project=project,
                    metadata={"module": str(resolved_module), "action": str(required), "path": request.path},
                )
                return False
            return True

    return _HasModulePermission


def HasOrganizationModulePermission(module=None, action=None):
    """Organization-scoped. The view must expose `get_organization()`."""

    class _HasOrganizationModulePermission(BasePermission):
        _authz_module = module

        def has_permission(self, request, view):
            if not (request.user and request.user.is_authenticated):
                return False

            resolved_module = _module_for(view, module)
            organization = view.get_organization()
            grid = organization_grid_for_request(request, organization)
            if grid is None or not can(grid, resolved_module, Action.VIEW):
                raise Http404

            _note_break_glass(request, organization=organization)

            required = _required_action(request, view, action)
            if not can(grid, resolved_module, required):
                record(
                    AuditEvent.Event.AUTHZ_DENIED,
                    request=request,
                    organization=organization,
                    metadata={"module": str(resolved_module), "action": str(required), "path": request.path},
                )
                return False
            return True

    return _HasOrganizationModulePermission
