from django.conf import settings
from django.db import models


class Organization(models.Model):
    class Plan(models.TextChoices):
        FREE = "free", "Free"
        PRO = "pro", "Pro"
        ENTERPRISE = "enterprise", "Enterprise"

    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    plan = models.CharField(max_length=20, choices=Plan.choices, default=Plan.FREE)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class OrganizationMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        # See ROLES_AND_PERMISSIONS.md and the note on UserProjectRole.Role.
        BILLING = "billing", "Billing"
        AUDITOR = "auditor", "Auditor"
        MEMBER = "member", "Member"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="organization_memberships"
    )
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)
    # NULL means "resolve through the builtin RoleProfile whose code equals
    # `role`" — which is how every row created before ROLES_AND_PERMISSIONS.md
    # behaves, and why this deployment changes nobody's access (§D-11).
    # Once set, the profile is authoritative and `role` is only a display label.
    role_profile = models.ForeignKey(
        "authz.RoleProfile",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="org_assignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "organization")

    def __str__(self):
        return f"{self.user} @ {self.organization} ({self.role})"
