from rest_framework import serializers

from .enums import (
    ALL_ACTIONS,
    MODULES_BY_SCOPE,
    ORGANIZATION_MODULES,
    PROJECT_MODULES,
    Action,
    Module,
    ProjectAccess,
    Scope,
    closure,
)
from .models import ModulePermission, RoleProfile


class GridField(serializers.Field):
    """The whole grid as `{module: [action, ...]}`.

    A field rather than a nested serializer because the grid is what an
    administrator actually manipulates — one object, one PATCH. Modules absent
    from the mapping simply have no permission, which is the same "no row = no
    access" convention the model uses (§D-3).
    """

    def to_representation(self, grid):
        # DRF calls `RoleProfile.grid()` for us — `get_attribute` invokes a
        # simple callable — so what arrives here is already the mapping.
        return {module: sorted(actions) for module, actions in grid.items()}

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Expected an object of {module: [actions]}.")
        scope = self.parent.initial_data.get("scope") or getattr(self.parent.instance, "scope", None)
        allowed_modules = MODULES_BY_SCOPE.get(scope, frozenset(Module.values))
        cleaned = {}
        for module, actions in data.items():
            if module not in allowed_modules:
                raise serializers.ValidationError(
                    {module: f"Not addressable by a {scope or 'this'} role."}
                )
            if not isinstance(actions, (list, tuple, set)):
                raise serializers.ValidationError({module: "Expected a list of actions."})
            unknown = sorted(set(actions) - ALL_ACTIONS)
            if unknown:
                raise serializers.ValidationError({module: f"Unknown action(s): {', '.join(unknown)}."})
            # Normalised here as well as on the model so that what the API
            # echoes back is what was actually stored — an administrator who
            # ticks `manage` alone must see `edit` and `view` come back ticked.
            resolved = closure(actions)
            if resolved:
                cleaned[module] = resolved
        return cleaned


def _legacy_role_values(scope):
    """The values the assignment model's `role` column still accepts.

    Imported lazily: `apps.projects` and `apps.organizations` both import from
    `apps.authz`, so a module-level import here would close the cycle.
    """
    from apps.organizations.models import OrganizationMembership
    from apps.projects.models import UserProjectRole

    model = OrganizationMembership if scope == Scope.ORGANIZATION else UserProjectRole
    return set(model.Role.values)


class RoleProfileSerializer(serializers.ModelSerializer):
    grid = GridField(required=False)
    assignment_count = serializers.SerializerMethodField()
    editable = serializers.SerializerMethodField()
    legacy_role = serializers.SerializerMethodField()

    class Meta:
        model = RoleProfile
        fields = (
            "id",
            "code",
            "name",
            "description",
            "scope",
            "project_access",
            "is_builtin",
            "is_system",
            "legacy_role",
            "cloned_from",
            "grid",
            "assignment_count",
            "editable",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("is_builtin", "is_system", "cloned_from", "created_at", "updated_at")

    def get_legacy_role(self, profile):
        """How to address this profile when assigning it — the value to put in
        the `role` column, or `null` when there is none.

        Most builtins are named after a legacy role and can be assigned that
        way, which is what keeps rows created before this chantier readable.
        `member_scoped` is the exception that proves the rule: it exists
        *because* it has no legacy counterpart, so it must be addressed by
        profile id like any custom role. A client that assumed "builtin ⇒ its
        code is a valid role" sent `role="member_scoped"` and got a validation
        error — hence this field rather than a convention.
        """
        if not profile.is_builtin:
            return None
        return profile.code if profile.code in _legacy_role_values(profile.scope) else None

    def get_assignment_count(self, profile):
        return profile.project_assignments.count() + profile.org_assignments.count()

    def get_editable(self, profile):
        """Mirrors `_RoleProfileViewSetBase.assert_writable`. A screen that
        shows an enabled Save button on something the API will refuse is worse
        than one that shows nothing."""
        if profile.is_builtin or profile.is_system:
            return False
        owning_project_id = self.context.get("owning_project_id")
        if owning_project_id is not None:
            return profile.project_id == owning_project_id
        return profile.project_id is None

    def validate(self, attrs):
        scope = attrs.get("scope") or getattr(self.instance, "scope", None)
        project_access = attrs.get("project_access") or getattr(
            self.instance, "project_access", ProjectAccess.NONE
        )
        if scope == Scope.PROJECT and project_access != ProjectAccess.NONE:
            raise serializers.ValidationError(
                {"project_access": "Only an organization role can grant access to projects."}
            )
        return attrs

    def _write_grid(self, profile, grid):
        profile.permissions.all().delete()
        ModulePermission.objects.bulk_create(
            [
                ModulePermission.from_actions(profile=profile, module=module, actions=actions)
                for module, actions in grid.items()
            ]
        )

    def create(self, validated_data):
        grid = validated_data.pop("grid", None) or {}
        profile = RoleProfile.objects.create(**validated_data)
        self._write_grid(profile, grid)
        return profile

    def update(self, instance, validated_data):
        grid = validated_data.pop("grid", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if grid is not None:
            self._write_grid(instance, grid)
        return instance


class RoleProfileCloneSerializer(serializers.Serializer):
    """A custom role is always born from a clone (§D-4): building a grid from
    nothing is what turns a thirty-second task into forty-eight checkboxes."""

    clone_from = serializers.PrimaryKeyRelatedField(queryset=RoleProfile.objects.all())
    code = serializers.SlugField(max_length=64)
    name = serializers.CharField(max_length=100)
    description = serializers.CharField(required=False, allow_blank=True, default="")


class MyPermissionsSerializer(serializers.Serializer):
    """What the frontend reads to build the sidebar and hide actions. It never
    re-derives the matrix — it reads a result the server already resolved
    (§D-8), which is what keeps the two from drifting apart."""

    modules = serializers.DictField(child=serializers.ListField(child=serializers.CharField()))
    roles = serializers.ListField(child=serializers.CharField())
    source = serializers.CharField()


def grid_payload(grid):
    return {module: sorted(actions) for module, actions in (grid or {}).items()}


ACTION_CHOICES = [{"value": value, "label": label} for value, label in Action.choices]


def module_catalog():
    """The vocabulary the Roles screen renders its rows from. Served by the API
    rather than duplicated in TypeScript: a module added in Python must not
    need a frontend release to become configurable."""
    labels = dict(Module.choices)
    return {
        scope: [{"value": module, "label": labels[module]} for module in modules]
        # Sidebar order, not set order: the Roles screen renders its rows in
        # the order the user meets the modules in the product.
        for scope, modules in ((Scope.PROJECT, PROJECT_MODULES), (Scope.ORGANIZATION, ORGANIZATION_MODULES))
    }
