"""Turning role assignments into an effective permission grid.

A *grid* is `{module: frozenset(actions)}`. A module absent from the grid means
no access at all — there is no explicit deny anywhere in this model (§D-5).

The resolver is a pure function of (user, project) and is deliberately not
cached across requests: grids change rarely but must take effect *immediately*.
A Redis cache would open a window during which a revoked access still works,
which is exactly the kind of gap a client questionnaire asks about. Within a
single request the result is memoized on the request object, which is enough —
a request touches one project.

Query cost is bounded and independent of how many roles the caller holds: four
queries whatever the assignment count, never one per role.
"""

from apps.organizations.models import OrganizationMembership
from apps.projects.models import UserProjectRole

from .enums import (
    ALL_ACTIONS,
    ORGANIZATION_MODULES,
    PROJECT_MODULES,
    Action,
    ProjectAccess,
    Scope,
    closure,
)
from .models import RoleProfile

VIEW_ONLY = frozenset({Action.VIEW})


def full_grid(modules=PROJECT_MODULES):
    return {module: ALL_ACTIONS for module in modules}


def view_only_grid(modules=PROJECT_MODULES):
    return {module: VIEW_ONLY for module in modules}


def can(grid, module, action):
    """The single read accessor. Takes a grid, never hits the database."""
    return bool(grid) and action in grid.get(module, frozenset())


def merge(*grids):
    """Union — the OR of every action of every grid (§D-5).

    Union rather than intersection or "strongest role wins": holding several
    roles is a real, additive case (someone is *both* an analyst and an agents
    engineer), and `UserProjectRole` has always been unique on
    (user, project, role), not (user, project).
    """
    merged = {}
    for grid in grids:
        for module, actions in (grid or {}).items():
            if actions:
                merged[module] = merged.get(module, frozenset()) | frozenset(actions)
    return merged


def _load_profiles(profile_ids, builtin_keys):
    """Fetch the RoleProfile rows needed for one resolution, with their grids,
    in one query plus its prefetch — regardless of how many are needed.

    `builtin_keys` is a set of (scope, code) for assignments whose
    `role_profile` is NULL, i.e. rows created before this chantier: they
    resolve through the builtin coded like their legacy `role` string.
    """
    from django.db.models import Q

    condition = Q(pk__in=profile_ids) if profile_ids else Q(pk__in=[])
    for scope, code in builtin_keys:
        condition |= Q(is_builtin=True, scope=scope, code=code)
    if not profile_ids and not builtin_keys:
        return {}, {}

    profiles = RoleProfile.objects.filter(condition).prefetch_related("permissions")
    by_id, by_key = {}, {}
    for profile in profiles:
        by_id[profile.pk] = profile
        if profile.is_builtin:
            by_key[(profile.scope, profile.code)] = profile
    return by_id, by_key


def _resolve(assignment, scope, by_id, by_key):
    """The profile a single assignment resolves to, or None if it dangles."""
    if assignment.role_profile_id:
        return by_id.get(assignment.role_profile_id)
    return by_key.get((scope, assignment.role))


def _grid_of(profile):
    if profile is None:
        return {}
    # closure() again, on top of the normalization already done on save: a row
    # written by raw SQL or by a future data migration must not be able to
    # produce a grid claiming `manage` without `view`.
    return {perm.module: closure(perm.actions) for perm in profile.permissions.all() if perm.actions}


def effective_project_grid(user, project):
    """The grid a user holds on a project.

    Returns **None** — distinct from an empty grid — when the caller is not a
    member of the owning organization. Callers translate that into `Http404`,
    keeping the existing convention of never revealing that a resource exists
    (apps/projects/permissions.py:41-42).
    """
    if user is None or not user.is_authenticated:
        return None
    if user.is_superuser:
        # Break-glass. Recorded by the permission layer, not here: the resolver
        # stays free of side effects so it can be called from anywhere.
        return full_grid(PROJECT_MODULES)

    membership = OrganizationMembership.objects.filter(
        user=user, organization_id=project.organization_id
    ).first()
    if membership is None:
        return None

    project_roles = list(UserProjectRole.objects.filter(user=user, project=project))

    profile_ids = {membership.role_profile_id} | {r.role_profile_id for r in project_roles}
    profile_ids.discard(None)
    builtin_keys = set()
    if not membership.role_profile_id:
        builtin_keys.add((Scope.ORGANIZATION, membership.role))
    builtin_keys |= {(Scope.PROJECT, r.role) for r in project_roles if not r.role_profile_id}

    by_id, by_key = _load_profiles(profile_ids, builtin_keys)

    org_profile = _resolve(membership, Scope.ORGANIZATION, by_id, by_key)
    implicit = {}
    if org_profile is not None:
        if org_profile.project_access == ProjectAccess.FULL:
            implicit = full_grid(PROJECT_MODULES)
        elif org_profile.project_access == ProjectAccess.VIEW:
            implicit = view_only_grid(PROJECT_MODULES)

    explicit = [_grid_of(_resolve(role, Scope.PROJECT, by_id, by_key)) for role in project_roles]
    return merge(implicit, *explicit)


def effective_organization_grid(user, organization):
    """The grid a user holds on an organization itself. Same None convention."""
    if user is None or not user.is_authenticated:
        return None
    if user.is_superuser:
        return full_grid(ORGANIZATION_MODULES)

    membership = OrganizationMembership.objects.filter(user=user, organization=organization).first()
    if membership is None:
        return None

    profile_ids = {membership.role_profile_id} - {None}
    builtin_keys = set() if membership.role_profile_id else {(Scope.ORGANIZATION, membership.role)}
    by_id, by_key = _load_profiles(profile_ids, builtin_keys)
    return _grid_of(_resolve(membership, Scope.ORGANIZATION, by_id, by_key))


def project_grid_for_request(request, project):
    """Memoized per request. A grid revoked mid-request stays in force for that
    request only — there is no cross-request cache anywhere (see module docstring)."""
    cache = getattr(request, "_authz_project_grids", None)
    if cache is None:
        cache = {}
        request._authz_project_grids = cache
    if project.pk not in cache:
        cache[project.pk] = effective_project_grid(request.user, project)
    return cache[project.pk]


def organization_grid_for_request(request, organization):
    cache = getattr(request, "_authz_org_grids", None)
    if cache is None:
        cache = {}
        request._authz_org_grids = cache
    if organization.pk not in cache:
        cache[organization.pk] = effective_organization_grid(request.user, organization)
    return cache[organization.pk]
