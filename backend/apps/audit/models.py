"""Security audit trail.

Deliberately one flat, append-only table rather than a per-domain log: the
question an auditor asks is "what happened to access, and when", across
organizations, projects and account changes at once. Splitting it by domain
makes that query a join of five tables and the answer unconvincing.

This app is the reusable base for structured security events
(docs/SECURITY_REVIEW.md C-06). ROLES_AND_PERMISSIONS.md defines the
access-control events; other chantiers add their own event names without
touching this model.
"""

from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    class Event(models.TextChoices):
        ROLE_PROFILE_CREATED = "role_profile.created", "Role profile created"
        ROLE_PROFILE_UPDATED = "role_profile.updated", "Role profile updated"
        ROLE_PROFILE_DELETED = "role_profile.deleted", "Role profile deleted"
        PROJECT_ROLE_GRANTED = "project_role.granted", "Project role granted"
        PROJECT_ROLE_REVOKED = "project_role.revoked", "Project role revoked"
        ORG_MEMBERSHIP_CHANGED = "org_membership.changed", "Organization membership changed"
        AUTHZ_DENIED = "authz.denied", "Authorization denied"
        SUPERUSER_ACCESS = "superuser.access", "Superuser break-glass access"

    # Not constrained to Event.choices: other chantiers (auth.*, secret.*,
    # admin.action) write here too, and a CharField keeps this app free of
    # dependencies on theirs.
    event = models.CharField(max_length=64, db_index=True)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Snapshot taken at write time. SET_NULL keeps the row when an account is
    # deleted; without this label the row would survive having forgotten who
    # acted, which is the one thing an audit trail may not do.
    actor_label = models.CharField(max_length=255, blank=True, default="")

    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    project = models.ForeignKey(
        "projects.Project", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    target_type = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    target_label = models.CharField(max_length=255, blank=True, default="")

    # Never a secret value, never a password, never a token. Grid diffs, role
    # codes, denied (module, action) pairs — that is the whole intended range.
    metadata = models.JSONField(default=dict, blank=True)

    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["organization", "-created_at"]),
            models.Index(fields=["actor", "-created_at"]),
        ]
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.event} by {self.actor_label or 'system'}"
