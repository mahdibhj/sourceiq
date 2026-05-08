"""Moving one organization from the legacy grids to the recommended ones.

The mechanism is **clone and reassign**, never "edit the template":

* platform templates stay frozen at the original role-based behaviour, so an
  organization that has not opted in keeps working exactly as before, and the
  baseline stays readable for anyone auditing what changed;
* the organization gets its own copy of each role, carrying the recommended
  grid, and its assignments are pointed at that copy.

The alternative — a data migration rewriting the templates — was rejected for
one reason: it revokes real people's access on deployment day, silently, with
nobody having decided anything (§D-11). Widening (organization owners gaining
the full project grid) would have been safe that way; tightening is not, and a
mechanism that is safe for half the changes is not a mechanism.

`compute_plan` never writes. `apply_plan` writes only what `compute_plan`
reported, so the diff shown on screen is the diff that gets applied.
"""

from django.db import transaction
from django.db.models import Q

from apps.audit.models import AuditEvent
from apps.audit.services import record
from apps.organizations.models import OrganizationMembership
from apps.projects.models import UserProjectRole

from .enums import ProjectAccess, Scope, closure
from .models import RoleProfile
from .recommended import (
    RECOMMENDED_ORGANIZATION_GRIDS,
    RECOMMENDED_PROJECT_ACCESS,
    RECOMMENDED_PROJECT_GRIDS,
)


def _sorted_grid(grid):
    # `str(...)` on purpose: a grid read from the database holds `Action`
    # members while the recommended table holds plain strings. Coercing here
    # means the diff on screen, the diff in the audit metadata and the diff a
    # test compares are all the same shape.
    return {str(module): sorted(str(action) for action in actions) for module, actions in grid.items() if actions}


def _grid_diff(before, after):
    """Only the modules that actually change, each with both sides. A full
    before/after would bury three real changes in twelve identical rows."""
    diff = {}
    before, after = _sorted_grid(before), _sorted_grid(after)
    for module in set(before) | set(after):
        left = before.get(module, [])
        right = after.get(module, [])
        if left != right:
            diff[module] = {"before": left, "after": right}
    return diff


def _assignments_for(organization, scope, code, builtin_id):
    """Everything in this organization that currently resolves to a given
    platform template — either explicitly, or by the NULL-means-`role` fallback
    that every original role-based row uses."""
    if scope == Scope.PROJECT:
        queryset = UserProjectRole.objects.filter(project__organization=organization)
    else:
        queryset = OrganizationMembership.objects.filter(organization=organization)
    # One Q, not two querysets OR-ed together: the project-scoped queryset
    # spans a join, and `qs | qs` over a join duplicates rows — which would
    # inflate the count shown on screen and break `.update()`.
    return queryset.filter(Q(role_profile_id=builtin_id) | Q(role_profile__isnull=True, role=code))


def compute_plan(organization):
    """What applying the recommended roles would change, and for how many
    people. Writes nothing."""
    changes = []
    for scope, recommended_grids in (
        (Scope.PROJECT, RECOMMENDED_PROJECT_GRIDS),
        (Scope.ORGANIZATION, RECOMMENDED_ORGANIZATION_GRIDS),
    ):
        for code, target_grid in recommended_grids.items():
            builtin = RoleProfile.objects.filter(
                is_builtin=True, scope=scope, code=code
            ).prefetch_related("permissions").first()
            if builtin is None:
                continue

            assignments = _assignments_for(organization, scope, code, builtin.pk)
            assignment_count = assignments.count()
            if assignment_count == 0:
                # Nothing to move. Creating an unused copy of every role would
                # clutter the list an administrator has to read.
                continue

            after_grid = {module: closure(actions) for module, actions in target_grid.items()}
            diff = _grid_diff(builtin.grid(), after_grid)

            target_access = RECOMMENDED_PROJECT_ACCESS.get(code, ProjectAccess.NONE)
            access_changes = (
                scope == Scope.ORGANIZATION and builtin.project_access != target_access
            )

            if not diff and not access_changes:
                continue

            changes.append(
                {
                    "scope": str(scope),
                    "code": code,
                    "name": builtin.name,
                    "assignment_count": assignment_count,
                    "grid_diff": diff,
                    "project_access": (
                        {"before": str(builtin.project_access), "after": str(target_access)}
                        if access_changes
                        else None
                    ),
                    "grid_after": _sorted_grid(after_grid),
                }
            )

    return {"changes": changes, "up_to_date": not changes}


def _clone_for(organization, builtin, scope, code):
    """The organization's own copy of a template.

    Reuses the copy from a previous run — that is what makes applying twice a
    no-op — but never hijacks a custom role the administrator happened to code
    the same way. In that case it takes a suffixed code rather than silently
    rewriting somebody's deliberate configuration.
    """
    existing = RoleProfile.objects.filter(
        organization=organization, project__isnull=True, scope=scope, cloned_from=builtin
    ).first()
    if existing is not None:
        return existing

    taken = RoleProfile.objects.filter(
        organization=organization, project__isnull=True, scope=scope, code=code
    ).exists()
    return RoleProfile.objects.create(
        organization=organization,
        project=None,
        scope=scope,
        code=f"{code}_recommended" if taken else code,
        name=builtin.name,
        description=builtin.description,
        cloned_from=builtin,
    )


@transaction.atomic
def apply_plan(organization, *, request=None):
    """Clone each affected role into the organization and repoint its
    assignments. Idempotent: a second run finds nothing left to change,
    because the assignments then resolve to a copy that already carries the
    recommended grid."""
    plan = compute_plan(organization)
    applied = []

    for change in plan["changes"]:
        scope = change["scope"]
        code = change["code"]
        builtin = RoleProfile.objects.get(is_builtin=True, scope=scope, code=code)

        clone = _clone_for(organization, builtin, scope, code)
        clone.project_access = (
            RECOMMENDED_PROJECT_ACCESS.get(code, ProjectAccess.NONE)
            if scope == Scope.ORGANIZATION
            else ProjectAccess.NONE
        )
        clone.save(update_fields=["project_access"])
        clone.set_grid(
            {module: set(actions) for module, actions in change["grid_after"].items()}
        )

        moved = _assignments_for(organization, scope, code, builtin.pk).update(role_profile=clone)
        applied.append({**change, "moved": moved, "profile_id": clone.pk})

        record(
            AuditEvent.Event.ROLE_PROFILE_UPDATED,
            request=request,
            organization=organization,
            target=clone,
            metadata={
                "change": "applied_recommended",
                "code": code,
                "scope": scope,
                "moved_assignments": moved,
                "grid_diff": change["grid_diff"],
                "project_access": change["project_access"],
            },
        )

    return {"applied": applied, "up_to_date": not applied}
