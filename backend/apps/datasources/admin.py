from django.contrib import admin

from .models import ApiConnection, ApiEndpoint, ApiTableBinding, DataSource, DBType


@admin.register(DBType)
class DBTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "kind", "driver", "default_port", "is_active")
    prepopulated_fields = {"code": ("name",)}


@admin.register(DataSource)
class DataSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "db_type", "host", "connection_status", "last_sync_at")
    list_filter = ("connection_status", "db_type")
    exclude = ("password_encrypted",)


@admin.register(ApiConnection)
class ApiConnectionAdmin(admin.ModelAdmin):
    list_display = ("datasource", "base_url", "auth_type", "odata_version")
    list_filter = ("auth_type",)
    # The secret never shows, not even to an admin — same rule as the password.
    exclude = ("auth_secret_encrypted",)


@admin.register(ApiEndpoint)
class ApiEndpointAdmin(admin.ModelAdmin):
    list_display = ("name", "group", "datasource", "path", "source", "is_active")
    list_filter = ("source", "is_active")
    search_fields = ("name", "path")


@admin.register(ApiTableBinding)
class ApiTableBindingAdmin(admin.ModelAdmin):
    list_display = ("ds_table", "endpoint", "json_path", "parent")
    raw_id_fields = ("ds_table", "endpoint", "parent")
