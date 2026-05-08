"""Role profiles and their permission grids.

A `RoleProfile` is a named set of module permissions. It is a table rather
than a `TextChoices` on purpose:
every client negotiation ends with "we need a role that does *almost* that",
and with an enumeration that sentence triggers a deployment.

Two independent axes, easy to confuse, so they are named apart:

* **scope** — what the profile can be *assigned to*: an OrganizationMembership
  or a UserProjectRole.
* **ownership** — where the profile is *defined*, carried by the nullable
  `organization` / `project` FKs: platform builtin (both NULL), organization
  custom, or project custom.

See ROLES_AND_PERMISSIONS.md.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .enums import ALL_ACTIONS, MODULES_BY_SCOPE, Action, Module, ProjectAccess, Scope


class RoleProfile(models.Model):
    code = models.SlugField(max_length=64)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, default="")
    scope = models.CharField(max_length=20, choices=Scope.choices)

    # Ownership. Both NULL = platform builtin. See the class docstring.
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_profiles",
    )
    project = models.ForeignKey(
        "projects.Project",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="role_profiles",
    )

    # Only meaningful on organization-scoped profiles: what this org role grants
    # implicitly on every project of the organization, before any explicit
    # UserProjectRole is considered (§D-5).
    project_access = models.CharField(
        max_length=20, choices=ProjectAccess.choices, default=ProjectAccess.NONE
    )

    is_builtin = models.BooleanField(default=False)
    # `owner`: never editable, never deletable, in any organization.
    is_system = models.BooleanField(default=False)
    cloned_from = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="clones"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # Three *partial* unique constraints rather than one on
            # (organization, project, code): in PostgreSQL a NULL is distinct
            # from every other NULL, so a plain unique tuple would happily
            # accept two builtins both coded "analyst".
            # `scope` is part of the key because the same word legitimately
            # names both an organization role and a project role — "owner"
            # exists at both levels and means different things.
            models.UniqueConstraint(
                fields=["scope", "code"],
                condition=Q(organization__isnull=True, project__isnull=True),
                name="uniq_builtin_role_profile_code",
            ),
            models.UniqueConstraint(
                fields=["organization", "scope", "code"],
                condition=Q(organization__isnull=False, project__isnull=True),
                name="uniq_org_role_profile_code",
            ),
            models.UniqueConstraint(
                fields=["project", "code"],
                condition=Q(project__isnull=False),
                name="uniq_project_role_profile_code",
            ),
            # A profile defined inside a project can only be a project role.
            models.CheckConstraint(
                condition=Q(project__isnull=True) | Q(scope=Scope.PROJECT),
                name="project_owned_profile_is_project_scoped",
            ),
            # Builtin ⟺ global. Nothing else may be global, and a builtin may
            # not belong to anyone.
            models.CheckConstraint(
                condition=(
                    Q(is_builtin=True, organization__isnull=True, project__isnull=True)
                    | Q(is_builtin=False)
                    & (Q(organization__isnull=False) | Q(project__isnull=False))
                ),
                name="builtin_role_profile_is_global",
            ),
            # project_access is an organization-role notion only.
            models.CheckConstraint(
                condition=Q(scope=Scope.ORGANIZATION) | Q(project_access=ProjectAccess.NONE),
                name="project_access_only_on_org_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["scope", "is_builtin"]),
        ]

    def __str__(self):
        if self.project_id:
            return f"{self.name} (project #{self.project_id})"
        if self.organization_id:
            return f"{self.name} ({self.organization_id})"
        return f"{self.name} (builtin)"

    def clean(self):
        if self.scope == Scope.PROJECT and self.project_access != ProjectAccess.NONE:
            raise ValidationError({"project_access": "Only organization roles can grant project access."})
        if self.project_id and self.scope != Scope.PROJECT:
            raise ValidationError({"scope": "A profile defined inside a project must be project-scoped."})

    def grid(self):
        """{module: frozenset(actions)} — modules with no permission row are
        simply absent, which is what "no access" means everywhere here."""
        return {perm.module: perm.actions for perm in self.permissions.all() if perm.actions}

    def set_grid(self, grid):
        """Replace the whole grid. Used by the seeds, the clone path and tests;
        the API serializer patches module by module instead."""
        self.permissions.all().delete()
        ModulePermission.objects.bulk_create(
            [
                ModulePermission.from_actions(profile=self, module=module, actions=actions)
                for module, actions in grid.items()
                if actions
            ]
        )


class ModulePermission(models.Model):
    """One row per (profile, module). No row at all means no access — there is
    no "explicit deny", by design (§D-5)."""

    profile = models.ForeignKey(RoleProfile, on_delete=models.CASCADE, related_name="permissions")
    module = models.CharField(max_length=32, choices=Module.choices)

    can_view = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_run = models.BooleanField(default=False)
    can_approve = models.BooleanField(default=False)
    can_manage = models.BooleanField(default=False)

    _FIELD_BY_ACTION = {
        Action.VIEW: "can_view",
        Action.EDIT: "can_edit",
        Action.RUN: "can_run",
        Action.APPROVE: "can_approve",
        Action.MANAGE: "can_manage",
    }

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "module"], name="uniq_module_perm_per_profile"),
        ]

    def __str__(self):
        return f"{self.profile_id}:{self.module} {'/'.join(sorted(self.actions)) or '-'}"

    @property
    def actions(self):
        return frozenset(
            action for action, field in self._FIELD_BY_ACTION.items() if getattr(self, field)
        )

    @classmethod
    def from_actions(cls, *, profile, module, actions):
        instance = cls(profile=profile, module=module)
        instance.apply_actions(actions)
        return instance

    def apply_actions(self, actions):
        from .enums import closure

        resolved = closure(actions)
        for action, field in self._FIELD_BY_ACTION.items():
            setattr(self, field, action in resolved)

    def _normalize(self):
        """Raise the implied booleans (§D-3). Deliberately *lifts* what is
        missing instead of raising: a grid ticked in any order from the UI
        normalizes itself rather than rejecting the administrator's click."""
        self.apply_actions(self.actions)

    def clean(self):
        self._normalize()
        allowed = MODULES_BY_SCOPE[self.profile.scope]
        if self.module not in allowed:
            raise ValidationError(
                {"module": f"Module '{self.module}' is not addressable by a {self.profile.scope} role."}
            )

    def save(self, *args, **kwargs):
        # Normalizing here and not only in clean(): Model.save() does not call
        # clean(), and no caller should be able to persist a row claiming
        # `manage` without `view`.
        self._normalize()
        return super().save(*args, **kwargs)


def full_grid(modules):
    """Every action on every given module — the owner/admin grid, and the
    superuser break-glass grid."""
    return {module: ALL_ACTIONS for module in modules}
