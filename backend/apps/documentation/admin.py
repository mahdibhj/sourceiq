from django.contrib import admin

from .models import (
    DocExport,
    DocSection,
    DocSnapshot,
    DocTemplate,
    DocTheme,
    Document,
)


@admin.register(DocTheme)
class DocThemeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "project", "is_builtin", "page_format")
    list_filter = ("is_builtin", "page_format", "cover_style")
    search_fields = ("name", "code")


@admin.register(DocTemplate)
class DocTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "audience", "project", "is_builtin")
    list_filter = ("is_builtin", "audience")
    search_fields = ("name", "code")


class DocSectionInline(admin.TabularInline):
    model = DocSection
    extra = 0
    fields = ("ordinal_position", "block_type", "title", "parent_section", "is_included")
    ordering = ("ordinal_position", "id")


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "project", "audience", "status", "is_archived", "updated_at")
    list_filter = ("status", "audience", "is_archived")
    search_fields = ("title", "subtitle")
    raw_id_fields = ("project", "template", "theme", "current_snapshot", "created_by")
    inlines = [DocSectionInline]


@admin.register(DocSnapshot)
class DocSnapshotAdmin(admin.ModelAdmin):
    list_display = ("document", "version", "title", "theme_code", "built_at")
    search_fields = ("title",)
    raw_id_fields = ("document", "built_by")


@admin.register(DocExport)
class DocExportAdmin(admin.ModelAdmin):
    list_display = ("snapshot", "format", "status", "file_size", "created_at", "completed_at")
    list_filter = ("format", "status")
    raw_id_fields = ("snapshot", "requested_by")
