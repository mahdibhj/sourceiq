from django.contrib import admin

from .models import WorkflowDefinition, WorkflowEdge, WorkflowNode


class WorkflowNodeInline(admin.TabularInline):
    model = WorkflowNode
    extra = 0


@admin.register(WorkflowDefinition)
class WorkflowDefinitionAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "status", "created_by", "updated_at")
    list_filter = ("status",)
    search_fields = ("name",)
    inlines = (WorkflowNodeInline,)


@admin.register(WorkflowNode)
class WorkflowNodeAdmin(admin.ModelAdmin):
    list_display = ("label", "workflow", "node_type", "parent_node", "position_x", "position_y")
    list_filter = ("node_type",)


@admin.register(WorkflowEdge)
class WorkflowEdgeAdmin(admin.ModelAdmin):
    list_display = ("source_node", "target_node", "edge_type")
    list_filter = ("edge_type",)
