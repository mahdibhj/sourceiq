from django.contrib.auth.models import User
from rest_framework import serializers

from apps.accounts.serializers import UserSummarySerializer
from apps.authz.resolver import project_grid_for_request
from apps.authz.serializers import grid_payload
from apps.organizations.models import OrganizationMembership

from apps.authz.enums import Scope

from .models import Project, UserProjectRole


class ProjectSerializer(serializers.ModelSerializer):
    owner = UserSummarySerializer(read_only=True)
    my_roles = serializers.SerializerMethodField()
    my_permissions = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = (
            "id",
            "organization",
            "name",
            "description",
            "owner",
            "status",
            "my_roles",
            "my_permissions",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "organization", "owner", "created_at", "updated_at")

    def get_my_roles(self, obj):
        request = self.context.get("request")
        if not request:
            return []
        return list(UserProjectRole.objects.filter(user=request.user, project=obj).values_list("role", flat=True))

    def get_my_permissions(self, obj):
        """The resolved grid, carried on the project itself so the shell can
        build the sidebar without a second round trip. `my_roles` stays beside
        it: the roles are what an administrator recognises, the grid is what
        the UI actually branches on (ROLES_AND_PERMISSIONS.md).

        Memoised per request by the resolver, so serialising a list of projects
        costs one resolution per project and not one per field access.
        """
        request = self.context.get("request")
        if not request:
            return {}
        return grid_payload(project_grid_for_request(request, obj))


class ProjectMemberSerializer(serializers.ModelSerializer):
    user = UserSummarySerializer(read_only=True)
    role_label = serializers.SerializerMethodField()

    class Meta:
        model = UserProjectRole
        fields = ("id", "user", "role", "role_profile", "role_label", "created_at")
        read_only_fields = fields

    def get_role_label(self, obj):
        """What the members table shows. A custom profile's name when one is
        attached, the legacy role's display name otherwise — so a row created
        before this chantier still reads as "Architect", not "architect"."""
        if obj.role_profile_id:
            return obj.role_profile.name
        return obj.get_role_display()


class ProjectMemberCreateSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(write_only=True)

    class Meta:
        model = UserProjectRole
        fields = ("id", "email", "role", "role_profile", "created_at")
        read_only_fields = ("id", "created_at")

    def validate_email(self, value):
        try:
            self._target_user = User.objects.get(email=value)
        except User.DoesNotExist:
            raise serializers.ValidationError("No user found with this email address.")
        return value

    def validate(self, attrs):
        project = self.context["project"]
        if not OrganizationMembership.objects.filter(
            user=self._target_user, organization=project.organization
        ).exists():
            raise serializers.ValidationError({"email": "This user is not a member of the organization yet."})
        if UserProjectRole.objects.filter(user=self._target_user, project=project, role=attrs["role"]).exists():
            raise serializers.ValidationError({"role": "This user already has that role on the project."})
        profile = attrs.get("role_profile")
        if profile is not None:
            if profile.scope != Scope.PROJECT:
                raise serializers.ValidationError(
                    {"role_profile": "This is an organization role; it cannot be given on a project."}
                )
            # Assignable here means: a platform template, one of this
            # organization's roles, or one defined inside this very project.
            # Anything else would let an admin borrow another tenant's role.
            assignable = (
                profile.is_builtin
                or (profile.project_id == project.pk)
                or (profile.project_id is None and profile.organization_id == project.organization_id)
            )
            if not assignable:
                raise serializers.ValidationError({"role_profile": "This role is not available on this project."})
        return attrs

    def create(self, validated_data):
        validated_data.pop("email")
        validated_data["user"] = self._target_user
        return UserProjectRole.objects.create(**validated_data)

    def to_representation(self, instance):
        return ProjectMemberSerializer(instance, context=self.context).data


class ProjectUiOrderSerializer(serializers.Serializer):
    order = serializers.ListField(child=serializers.CharField(max_length=255), allow_empty=True)

    def validate_order(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("order must not contain duplicate ids.")
        return value


class ProjectMemberRoleUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserProjectRole
        fields = ("id", "role", "role_profile")
        read_only_fields = ("id",)

    def validate_role(self, value):
        instance = self.instance
        if instance and instance.role == UserProjectRole.Role.OWNER and value != UserProjectRole.Role.OWNER:
            remaining_owners = (
                UserProjectRole.objects.filter(project=instance.project, role=UserProjectRole.Role.OWNER)
                .exclude(pk=instance.pk)
                .count()
            )
            if remaining_owners == 0:
                raise serializers.ValidationError("Cannot demote the last owner of a project.")
        return value

    def to_representation(self, instance):
        return ProjectMemberSerializer(instance, context=self.context).data
