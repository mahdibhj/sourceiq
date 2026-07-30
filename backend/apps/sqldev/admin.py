from django.contrib import admin

from .models import QueryExec, QueryExecMessage, RoutineScan, SourceRoutine


class QueryExecMessageInline(admin.TabularInline):
    model = QueryExecMessage
    extra = 0


@admin.register(QueryExec)
class QueryExecAdmin(admin.ModelAdmin):
    list_display = ("id", "project", "datasource", "status", "updated_at")
    list_filter = ("status", "llm_provider")
    inlines = (QueryExecMessageInline,)


@admin.register(SourceRoutine)
class SourceRoutineAdmin(admin.ModelAdmin):
    list_display = ("id", "datasource", "kind", "schema_name", "name", "fetched_at")
    list_filter = ("kind",)


@admin.register(RoutineScan)
class RoutineScanAdmin(admin.ModelAdmin):
    list_display = ("id", "datasource", "status", "routine_count", "finished_at")
