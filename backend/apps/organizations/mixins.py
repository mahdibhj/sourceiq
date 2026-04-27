from .models import OrganizationMembership


class OrganizationScopedQuerySetMixin:
    """Restricts a ViewSet's queryset to objects belonging to organizations the current
    user is a member of.

    Subclasses set `organization_field` to the lookup path from the model to its
    Organization FK (default: "organization"; use e.g. "project__organization" for
    models nested deeper under a project).
    """

    organization_field = "organization"

    def get_queryset(self):
        queryset = super().get_queryset()
        member_org_ids = OrganizationMembership.objects.filter(user=self.request.user).values_list(
            "organization_id", flat=True
        )
        return queryset.filter(**{f"{self.organization_field}_id__in": member_org_ids})
