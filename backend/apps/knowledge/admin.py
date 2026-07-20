from django.contrib import admin

from .models import DocInsight, DocSection, DsDocument


@admin.register(DsDocument)
class DsDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "datasource", "content_type", "analysis_status", "created_at")
    list_filter = ("content_type", "source_kind", "analysis_status")
    search_fields = ("title",)


@admin.register(DocSection)
class DocSectionAdmin(admin.ModelAdmin):
    list_display = ("document", "order", "heading", "char_count")
    search_fields = ("heading",)


@admin.register(DocInsight)
class DocInsightAdmin(admin.ModelAdmin):
    list_display = ("kind", "statement", "ds_table", "ds_column", "confidence", "status")
    list_filter = ("kind", "status")
    search_fields = ("statement",)
