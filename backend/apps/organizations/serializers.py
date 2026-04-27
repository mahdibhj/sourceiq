from django.contrib.auth.models import User
from django.utils.text import slugify
from rest_framework import serializers

from apps.accounts.serializers import UserSummarySerializer
from apps.authz.enums import Scope

from .models import Organization, OrganizationMembership


class OrganizationSerializer(serializers.ModelSerializer):
    slug = serializers.SlugField(required=False)
    my_role = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = (
            "id",
            "name",
            "slug",
            "plan",
            "is_active",
            "member_count",
            "my_role",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def get_my_role(self, obj):
        request = self.context.get("request")
        if not request:
            return None
        membership = next((m for m in obj.memberships.all() if m.user_id == request.user.id), None)
        return membership.role if membership else None

    def get_member_count(self, obj):
        return obj.memberships.count()

    def validate_slug(self, value):
        return slugify(value)

    def create(self, validated_data):
        if not validated_data.get("slug"):
            validated_data["slug"] = self._unique_slug(validated_data["name"])
        return super().create(validated_data)

    @staticmethod
    def _unique_slug(name):
        base = slugify(name)
        slug = base
        suffix = 1
        while Organization.objects.filter(slug=slug).exists():
            suffix += 1
            slug = f"{base}-{suffix}"
        return slug


class MembershipSerializer(serializers.ModelSerializer):
    user = UserSummarySerializer(read_only=True)
    role_label = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationMembership
        fields = ("id", "user", "role", "role_profile", "role_label", "created_at")
        read_only_fields = fields

    def get_role_label(self, obj):
        if obj.role_profile_id:
            return obj.role_profile.name
        return obj.get_role_display()


class MembershipCreateSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(write_only=True)

    class Meta:
        model = OrganizationMembership
        fields = ("id", "email", "role", "role_profile", "created_at")
        read_only_fields = ("id", "created_at")

    def validate_email(self, value):
        try:
            self._invited_user = User.objects.get(email=value)
        except User.DoesNotExist:
            raise serializers.ValidationError("No user found with this email address.")
        return value

    def validate(self, attrs):
        organization = self.context["organization"]
        if OrganizationMembership.objects.filter(user=self._invited_user, organization=organization).exists():
            raise serializers.ValidationError({"email": "This user is already a member of the organization."})
        _validate_org_profile(attrs.get("role_profile"), organization)
        return attrs

    def create(self, validated_data):
        validated_data.pop("email")
        validated_data["user"] = self._invited_user
        return OrganizationMembership.objects.create(**validated_data)

    def to_representation(self, instance):
        return MembershipSerializer(instance, context=self.context).data


def _validate_org_profile(profile, organization):
    """A membership may only carry a platform template or one of this
    organization's own organization-scoped roles. Without this check an admin
    could name another tenant's role by id and learn that it exists."""
    if profile is None:
        return
    if profile.scope != Scope.ORGANIZATION:
        raise serializers.ValidationError(
            {"role_profile": "This is a project role; it cannot be given on an organization."}
        )
    if not (profile.is_builtin or (profile.organization_id == organization.pk and profile.project_id is None)):
        raise serializers.ValidationError({"role_profile": "This role is not available in this organization."})


class MembershipRoleUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationMembership
        fields = ("id", "role", "role_profile")
        read_only_fields = ("id",)

    def validate(self, attrs):
        if "role_profile" in attrs:
            _validate_org_profile(attrs["role_profile"], self.instance.organization)
        return attrs

    def validate_role(self, value):
        instance = self.instance
        if instance and instance.role == OrganizationMembership.Role.OWNER and value != OrganizationMembership.Role.OWNER:
            remaining_owners = (
                OrganizationMembership.objects.filter(
                    organization=instance.organization, role=OrganizationMembership.Role.OWNER
                )
                .exclude(pk=instance.pk)
                .count()
            )
            if remaining_owners == 0:
                raise serializers.ValidationError("Cannot demote the last owner of an organization.")
        return value

    def to_representation(self, instance):
        return MembershipSerializer(instance, context=self.context).data
