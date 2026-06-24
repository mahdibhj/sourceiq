from django.urls import path

from .profiling_views import ProjectProfilingView
from .views import (
    DataSourceApproveAllDescriptionsView,
    DataSourceCatalogExportView,
    DataSourceDashboardView,
    DataSourceDeleteSmallTablesView,
    DataSourceIntrospectView,
    DataSourceNarrateColumnsView,
    DataSourceNarrateTablesView,
    DataSourceNarrateView,
    DataSourcePendingDescriptionsView,
    DataSourceProfileAllView,
    DataSourceQualityChecksRunView,
    DataSourceQueryConfigsViewSet,
    DataSourceSmallTablesCountView,
    DataSourceTablesViewSet,
    DsColumnViewSet,
    DsTableViewSet,
    ProjectQualityChecksView,
    ProjectQualityRulesView,
    ProjectQualityView,
    QualityRuleViewSet,
    ProjectRelationsView,
    RelationImportView,
    RelationViewSet,
    SchemaPreviewView,
    TableRelationsViewSet,
)

datasource_tables_list = DataSourceTablesViewSet.as_view({"get": "list"})
datasource_query_configs = DataSourceQueryConfigsViewSet.as_view({"get": "list", "post": "create"})
table_detail = DsTableViewSet.as_view({"get": "retrieve", "patch": "partial_update"})
table_profile = DsTableViewSet.as_view({"post": "profile"})
table_narrate = DsTableViewSet.as_view({"post": "narrate"})
table_narrate_columns = DsTableViewSet.as_view({"post": "narrate_columns"})
table_quick_preview = DsTableViewSet.as_view({"post": "quick_preview"})
table_relations_list = TableRelationsViewSet.as_view({"get": "list"})
table_relations_validate_all = TableRelationsViewSet.as_view({"post": "validate_all"})
column_detail = DsColumnViewSet.as_view({"patch": "partial_update"})
column_narrate = DsColumnViewSet.as_view({"post": "narrate"})
relation_create = RelationViewSet.as_view({"post": "create"})
relation_detail = RelationViewSet.as_view({"patch": "partial_update"})
quality_rule_detail = QualityRuleViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
quality_rule_run = QualityRuleViewSet.as_view({"post": "run"})

urlpatterns = [
    path("projects/<int:project_id>/quality/", ProjectQualityView.as_view(), name="project-quality"),
    path("projects/<int:project_id>/relations/", ProjectRelationsView.as_view(), name="project-relations"),
    path(
        "projects/<int:project_id>/quality-rules/", ProjectQualityRulesView.as_view(), name="project-quality-rules"
    ),
    path(
        "projects/<int:project_id>/quality-checks/", ProjectQualityChecksView.as_view(), name="project-quality-checks"
    ),
    path("quality-rules/<int:pk>/", quality_rule_detail, name="quality-rule-detail"),
    path("quality-rules/<int:pk>/run/", quality_rule_run, name="quality-rule-run"),
    path(
        "datasources/<int:datasource_id>/quality-checks/run/",
        DataSourceQualityChecksRunView.as_view(),
        name="datasource-quality-checks-run",
    ),
    path("datasources/<int:datasource_id>/introspect/", DataSourceIntrospectView.as_view(), name="datasource-introspect"),
    path(
        "datasources/<int:datasource_id>/schema-preview/", SchemaPreviewView.as_view(), name="datasource-schema-preview"
    ),
    path("datasources/<int:datasource_id>/dashboard/", DataSourceDashboardView.as_view(), name="datasource-dashboard"),
    path(
        "datasources/<int:datasource_id>/catalog-export/",
        DataSourceCatalogExportView.as_view(),
        name="datasource-catalog-export",
    ),
    path(
        "datasources/<int:datasource_id>/pending-descriptions/",
        DataSourcePendingDescriptionsView.as_view(),
        name="datasource-pending-descriptions",
    ),
    path(
        "datasources/<int:datasource_id>/approve-all-descriptions/",
        DataSourceApproveAllDescriptionsView.as_view(),
        name="datasource-approve-all-descriptions",
    ),
    path(
        "datasources/<int:datasource_id>/profile-all/", DataSourceProfileAllView.as_view(), name="datasource-profile-all"
    ),
    path("datasources/<int:datasource_id>/narrate/", DataSourceNarrateView.as_view(), name="datasource-narrate"),
    path(
        "datasources/<int:datasource_id>/narrate-tables/",
        DataSourceNarrateTablesView.as_view(),
        name="datasource-narrate-tables",
    ),
    path(
        "datasources/<int:datasource_id>/narrate-columns/",
        DataSourceNarrateColumnsView.as_view(),
        name="datasource-narrate-columns",
    ),
    path(
        "datasources/<int:datasource_id>/small-tables-count/",
        DataSourceSmallTablesCountView.as_view(),
        name="datasource-small-tables-count",
    ),
    path(
        "datasources/<int:datasource_id>/delete-small-tables/",
        DataSourceDeleteSmallTablesView.as_view(),
        name="datasource-delete-small-tables",
    ),
    path("datasources/<int:datasource_id>/tables/", datasource_tables_list, name="datasource-tables"),
    path("datasources/<int:datasource_id>/query-configs/", datasource_query_configs, name="datasource-query-configs"),
    path("tables/<int:pk>/", table_detail, name="table-detail"),
    path("tables/<int:pk>/profile/", table_profile, name="table-profile"),
    path("tables/<int:pk>/narrate/", table_narrate, name="table-narrate"),
    path("tables/<int:pk>/narrate-columns/", table_narrate_columns, name="table-narrate-columns"),
    path("tables/<int:pk>/quick-preview/", table_quick_preview, name="table-quick-preview"),
    path("tables/<int:pk>/relations/", table_relations_list, name="table-relations"),
    path("tables/<int:pk>/relations/validate-all/", table_relations_validate_all, name="table-relations-validate-all"),
    path("columns/<int:pk>/", column_detail, name="column-detail"),
    path("columns/<int:pk>/narrate/", column_narrate, name="column-narrate"),
    path("relations/", relation_create, name="relation-create"),
    path("relations/<int:pk>/", relation_detail, name="relation-detail"),
    path("relations/import/", RelationImportView.as_view(), name="relation-import"),
    path("projects/<int:project_id>/profiling/", ProjectProfilingView.as_view(), name="project-profiling"),
]
