from django.contrib import admin

from .models import Project, UserProjectRole


class UserProjectRoleInline(admin.TabularInline):
    model = UserProjectRole
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "status", "owner", "created_at")
    list_filter = ("status",)
    inlines = [UserProjectRoleInline]


@admin.register(UserProjectRole)
class UserProjectRoleAdmin(admin.ModelAdmin):
    list_display = ("user", "project", "role", "created_at")
    list_filter = ("role",)
