from django.urls import path

from .views import (
    DatasourceRoutineScanView,
    DatasourceRoutinesView,
    QueryExecDetailViewSet,
    QueryExecsViewSet,
    SourceRoutineDetailView,
)

query_execs_list = QueryExecsViewSet.as_view({"get": "list", "post": "create"})
query_exec_detail = QueryExecDetailViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "delete": "destroy"}
)
query_exec_chat = QueryExecDetailViewSet.as_view({"post": "chat"})
query_exec_suggest_tables = QueryExecDetailViewSet.as_view({"post": "suggest_tables"})
query_exec_related_knowledge = QueryExecDetailViewSet.as_view({"get": "related_knowledge"})
query_exec_preview = QueryExecDetailViewSet.as_view({"post": "preview"})
query_exec_finalize = QueryExecDetailViewSet.as_view({"post": "finalize"})
query_exec_lineage = QueryExecDetailViewSet.as_view({"get": "lineage"})
query_exec_archive = QueryExecDetailViewSet.as_view({"post": "archive"})
query_exec_unarchive = QueryExecDetailViewSet.as_view({"post": "unarchive"})

urlpatterns = [
    path("projects/<int:project_id>/query-execs/", query_execs_list, name="project-query-execs"),
    path("query-execs/<int:pk>/", query_exec_detail, name="query-exec-detail"),
    path("query-execs/<int:pk>/chat/", query_exec_chat, name="query-exec-chat"),
    path("query-execs/<int:pk>/suggest-tables/", query_exec_suggest_tables, name="query-exec-suggest-tables"),
    path(
        "query-execs/<int:pk>/related-knowledge/",
        query_exec_related_knowledge,
        name="query-exec-related-knowledge",
    ),
    path("query-execs/<int:pk>/preview/", query_exec_preview, name="query-exec-preview"),
    path("query-execs/<int:pk>/finalize/", query_exec_finalize, name="query-exec-finalize"),
    path("query-execs/<int:pk>/lineage/", query_exec_lineage, name="query-exec-lineage"),
    path("query-execs/<int:pk>/archive/", query_exec_archive, name="query-exec-archive"),
    path("query-execs/<int:pk>/unarchive/", query_exec_unarchive, name="query-exec-unarchive"),
    path("datasources/<int:datasource_id>/routines/", DatasourceRoutinesView.as_view(), name="datasource-routines"),
    path(
        "datasources/<int:datasource_id>/routines/scan/",
        DatasourceRoutineScanView.as_view(),
        name="datasource-routines-scan",
    ),
    path("routines/<int:pk>/", SourceRoutineDetailView.as_view(), name="source-routine-detail"),
]
