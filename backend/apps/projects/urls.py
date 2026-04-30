from django.urls import path

from .graph import ProjectGraphView
from .views import (
    OrganizationProjectsViewSet,
    ProjectDashboardBreakdownView,
    ProjectDashboardView,
    ProjectLineageView,
    ProjectMemberViewSet,
    ProjectUiOrderView,
    ProjectViewSet,
)

org_projects_list = OrganizationProjectsViewSet.as_view({"get": "list", "post": "create"})
project_detail = ProjectViewSet.as_view({"get": "retrieve", "patch": "partial_update"})
member_list = ProjectMemberViewSet.as_view({"get": "list", "post": "create"})
member_detail = ProjectMemberViewSet.as_view({"patch": "partial_update", "delete": "destroy"})

urlpatterns = [
    path("organizations/<slug:org_slug>/projects/", org_projects_list, name="org-project-list"),
    path("projects/<int:pk>/", project_detail, name="project-detail"),
    path("projects/<int:pk>/dashboard/", ProjectDashboardView.as_view(), name="project-dashboard"),
    path("projects/<int:pk>/lineage/", ProjectLineageView.as_view(), name="project-lineage"),
    path("projects/<int:pk>/graph/", ProjectGraphView.as_view(), name="project-graph"),
    path(
        "projects/<int:pk>/dashboard/breakdown/<str:tile>/",
        ProjectDashboardBreakdownView.as_view(),
        name="project-dashboard-breakdown",
    ),
    path("projects/<int:project_id>/ui-order/<str:scope>/", ProjectUiOrderView.as_view(), name="project-ui-order"),
    path("projects/<int:project_id>/members/", member_list, name="project-members"),
    path("projects/<int:project_id>/members/<int:pk>/", member_detail, name="project-member-detail"),
]
