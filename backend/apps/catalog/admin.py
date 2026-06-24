from django.contrib import admin

from .models import DsColumn, DsTable, QualityCheckResult, QualityRule, SqlQueryConfig, TableRelation


class DsColumnInline(admin.TabularInline):
    model = DsColumn
    extra = 0


@admin.register(DsTable)
class DsTableAdmin(admin.ModelAdmin):
    list_display = ("table_name", "schema_name", "datasource", "table_role", "documentation_status", "row_count")
    list_filter = ("table_role", "documentation_status")
    search_fields = ("table_name", "schema_name")
    inlines = [DsColumnInline]


@admin.register(TableRelation)
class TableRelationAdmin(admin.ModelAdmin):
    list_display = ("from_column", "to_column", "relation_type", "relationship_role", "is_validated")
    list_filter = ("relation_type", "relationship_role", "source", "is_validated")


@admin.register(SqlQueryConfig)
class SqlQueryConfigAdmin(admin.ModelAdmin):
    list_display = ("name", "datasource", "purpose", "is_active")
    list_filter = ("purpose", "is_active")


@admin.register(QualityRule)
class QualityRuleAdmin(admin.ModelAdmin):
    list_display = ("id", "rule_type", "ds_table", "column", "severity", "is_enabled")
    list_filter = ("rule_type", "severity", "is_enabled")


@admin.register(QualityCheckResult)
class QualityCheckResultAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "status", "violating_count", "datasource", "checked_at")
    list_filter = ("kind", "status")
