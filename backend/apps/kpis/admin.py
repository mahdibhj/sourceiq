from django.contrib import admin

from .models import DocResource, KpiDomain, KpiMetricLineage, ProjectKpi


@admin.register(KpiDomain)
class KpiDomainAdmin(admin.ModelAdmin):
    list_display = ("name", "code")
    search_fields = ("name", "code")


@admin.register(DocResource)
class DocResourceAdmin(admin.ModelAdmin):
    list_display = ("title", "project", "file_type", "extraction_status", "uploaded_by", "uploaded_at")
    list_filter = ("file_type", "extraction_status")
    search_fields = ("title",)


class KpiMetricLineageInline(admin.TabularInline):
    model = KpiMetricLineage
    extra = 0


@admin.register(ProjectKpi)
class ProjectKpiAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "domain", "status", "doc_resource", "duplicate_of", "created_at")
    list_filter = ("domain", "status")
    search_fields = ("name", "description")
    inlines = (KpiMetricLineageInline,)


@admin.register(KpiMetricLineage)
class KpiMetricLineageAdmin(admin.ModelAdmin):
    list_display = ("kpi", "ds_column", "role", "aggregation")
    list_filter = ("role", "aggregation")
