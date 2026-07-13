from django.contrib import admin

from .models import LLMCallLog, LLMProviderConfig


@admin.register(LLMProviderConfig)
class LLMProviderConfigAdmin(admin.ModelAdmin):
    list_display = ("project", "provider", "default_model", "is_active", "updated_at")
    list_filter = ("provider", "is_active")


@admin.register(LLMCallLog)
class LLMCallLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "project", "task_name", "provider", "status", "duration_ms", "triggered_by")
    list_filter = ("provider", "status", "task_name")
    search_fields = ("task_name",)
    readonly_fields = [f.name for f in LLMCallLog._meta.fields]

    def has_add_permission(self, request):
        return False
