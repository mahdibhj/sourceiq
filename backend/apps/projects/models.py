from django.conf import settings
from django.db import models

from apps.organizations.models import Organization


class Project(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="owned_projects")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class UserProjectRole(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        ARCHITECT = "architect", "Architect"
        SQL_DEV = "sql_dev", "SQL Dev"
        # See ROLES_AND_PERMISSIONS.md. These three have no older
        # counterpart, so nobody loses anything by their
        # arrival — what they mean lives in `authz.RoleProfile`, this
        # enumeration only keeps the legacy `role` column readable.
        ANALYST = "analyst", "Analyst"
        AI_ENGINEER = "ai_engineer", "AI Engineer"
        REVIEWER = "reviewer", "Reviewer"
        VIEWER = "viewer", "Viewer"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="project_roles")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="member_roles")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    # See OrganizationMembership.role_profile — same convention, same reason:
    # NULL resolves through the builtin profile coded like `role`.
    role_profile = models.ForeignKey(
        "authz.RoleProfile",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="project_assignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "project", "role")

    def __str__(self):
        return f"{self.user} @ {self.project} ({self.role})"


class ProjectUiOrder(models.Model):
    """Generic, per-(user, project) drag-reorder store. `scope` is an opaque
    namespaced string chosen entirely by the frontend feature (e.g.
    "kpi_domains", "kpi_lines:<domain_id>") — this model never parses or
    validates it, which is what lets any other screen reuse it later with its
    own scope strings and no migration. `order` is a flat
    list of opaque ids as strings; staleness (archived/deleted/reassigned
    ids) is resolved by the frontend merging stored order with live ids, not
    validated here — keeping this model fully generic."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ui_orders")
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="ui_orders")
    scope = models.CharField(max_length=100)
    order = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("user", "project", "scope")

    def __str__(self):
        return f"{self.user} @ {self.project} [{self.scope}]"
