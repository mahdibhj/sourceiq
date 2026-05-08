from django.contrib import admin

from .models import ModulePermission, RoleProfile


class ModulePermissionInline(admin.TabularInline):
    model = ModulePermission
    extra = 0
    fields = ("module", "can_view", "can_edit", "can_run", "can_approve", "can_manage")


@admin.register(RoleProfile)
class RoleProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "scope", "owner_label", "project_access", "is_builtin", "is_system")
    list_filter = ("scope", "is_builtin", "is_system", "project_access")
    search_fields = ("code", "name")
    inlines = [ModulePermissionInline]

    @admin.display(description="Defined in")
    def owner_label(self, obj):
        if obj.project_id:
            return f"project #{obj.project_id}"
        if obj.organization_id:
            return obj.organization.slug
        return "platform"

    def has_delete_permission(self, request, obj=None):
        # Builtins are seeded by migration and resolved by code; deleting one
        # would silently strip every membership that still points at it by name.
        if obj is not None and (obj.is_builtin or obj.is_system):
            return False
        return super().has_delete_permission(request, obj)
