from django.contrib import admin

from .models import WorkflowNodeRun, WorkflowRun


class WorkflowNodeRunInline(admin.TabularInline):
    model = WorkflowNodeRun
    extra = 0


@admin.register(WorkflowRun)
class WorkflowRunAdmin(admin.ModelAdmin):
    list_display = ("workflow", "session", "status", "langgraph_thread_id", "started_at", "finished_at")
    list_filter = ("status",)
    inlines = (WorkflowNodeRunInline,)


@admin.register(WorkflowNodeRun)
class WorkflowNodeRunAdmin(admin.ModelAdmin):
    list_display = ("run", "node_label", "node_type", "status", "loop_index", "started_at")
    list_filter = ("status", "node_type")
