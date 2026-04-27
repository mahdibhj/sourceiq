from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from apps.audit.models import AuditEvent
from apps.audit.services import record
from apps.authz.enums import Module
from apps.authz.permissions import HasOrganizationModulePermission

from .models import Organization, OrganizationMembership
from .serializers import (
    MembershipCreateSerializer,
    MembershipRoleUpdateSerializer,
    MembershipSerializer,
    OrganizationSerializer,
)


class OrganizationViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = OrganizationSerializer
    lookup_field = "slug"
    module = Module.ORG_SETTINGS

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["slug"])
        return self._organization

    def get_permissions(self):
        # `list` and `create` cannot be gated by an organization module: the
        # first spans every organization the caller belongs to, and the second
        # happens before any organization exists to hold a grid. Everything
        # else resolves against `org_settings`.
        if self.action in ("retrieve", "update", "partial_update"):
            return [HasOrganizationModulePermission(Module.ORG_SETTINGS)()]
        return [IsAuthenticated()]

    def get_queryset(self):
        return (
            Organization.objects.filter(memberships__user=self.request.user)
            .distinct()
            .prefetch_related("memberships")
            .order_by("name")
        )

    def perform_create(self, serializer):
        organization = serializer.save()
        OrganizationMembership.objects.create(
            user=self.request.user, organization=organization, role=OrganizationMembership.Role.OWNER
        )


class OrganizationMembershipViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = (HasOrganizationModulePermission(Module.ORG_MEMBERS),)

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get_queryset(self):
        return (
            OrganizationMembership.objects.filter(organization=self.get_organization())
            .select_related("user")
            .order_by("-role", "user__username")
        )

    def get_serializer_class(self):
        if self.action == "create":
            return MembershipCreateSerializer
        if self.action in ("update", "partial_update"):
            return MembershipRoleUpdateSerializer
        return MembershipSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["organization"] = self.get_organization()
        return context

    def perform_create(self, serializer):
        membership = serializer.save(organization=self.get_organization())
        self._audit(membership, "added")

    def perform_update(self, serializer):
        before = serializer.instance.role
        membership = serializer.save()
        self._audit(membership, "role_changed", role_before=before)

    def _audit(self, membership, change, **extra):
        record(
            AuditEvent.Event.ORG_MEMBERSHIP_CHANGED,
            request=self.request,
            organization=membership.organization,
            target=membership.user,
            target_label=membership.user.username,
            metadata={
                "change": change,
                "role": membership.role,
                "role_profile": membership.role_profile.code if membership.role_profile_id else None,
                **extra,
            },
        )

    def perform_destroy(self, instance):
        if instance.role == OrganizationMembership.Role.OWNER:
            remaining_owners = (
                OrganizationMembership.objects.filter(
                    organization=instance.organization, role=OrganizationMembership.Role.OWNER
                )
                .exclude(pk=instance.pk)
                .count()
            )
            if remaining_owners == 0:
                raise ValidationError("Cannot remove the last owner of an organization.")
        organization, user, role = instance.organization, instance.user, instance.role
        profile_code = instance.role_profile.code if instance.role_profile_id else None
        instance.delete()
        record(
            AuditEvent.Event.ORG_MEMBERSHIP_CHANGED,
            request=self.request,
            organization=organization,
            target=user,
            target_label=user.username,
            metadata={"change": "removed", "role": role, "role_profile": profile_code},
        )
