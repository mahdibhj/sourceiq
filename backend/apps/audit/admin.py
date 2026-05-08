from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "actor_label", "organization", "project", "target_label", "ip")
    list_filter = ("event", "created_at")
    search_fields = ("actor_label", "target_label", "event")
    date_hierarchy = "created_at"

    # Append-only, including from /admin/. An audit trail an administrator can
    # edit is not one.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
