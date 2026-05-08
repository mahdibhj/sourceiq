from django.urls import path

from .views import (
    AccessReviewView,
    AuditLogView,
    InheritedAccessView,
    ModuleCatalogView,
    MyOrganizationPermissionsView,
    MyProjectPermissionsView,
    OrganizationRoleProfileViewSet,
    ProjectRoleProfileViewSet,
    RecommendedRolesView,
)

org_role_profiles = OrganizationRoleProfileViewSet.as_view({"get": "list", "post": "create"})
org_role_profile_detail = OrganizationRoleProfileViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "put": "update", "delete": "destroy"}
)
project_role_profiles = ProjectRoleProfileViewSet.as_view({"get": "list", "post": "create"})
project_role_profile_detail = ProjectRoleProfileViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "put": "update", "delete": "destroy"}
)

urlpatterns = [
    path("authz/catalog/", ModuleCatalogView.as_view(), name="authz-catalog"),
    path(
        "projects/<int:project_id>/my-permissions/",
        MyProjectPermissionsView.as_view(),
        name="project-my-permissions",
    ),
    path(
        "organizations/<slug:org_slug>/my-permissions/",
        MyOrganizationPermissionsView.as_view(),
        name="organization-my-permissions",
    ),
    path(
        "organizations/<slug:org_slug>/role-profiles/",
        org_role_profiles,
        name="organization-role-profiles",
    ),
    path(
        "organizations/<slug:org_slug>/role-profiles/<int:pk>/",
        org_role_profile_detail,
        name="organization-role-profile-detail",
    ),
    path(
        "organizations/<slug:org_slug>/role-profiles/recommended/",
        RecommendedRolesView.as_view(),
        name="organization-recommended-roles",
    ),
    path(
        "organizations/<slug:org_slug>/inherited-access/",
        InheritedAccessView.as_view(),
        name="organization-inherited-access",
    ),
    path(
        "organizations/<slug:org_slug>/audit/",
        AuditLogView.as_view(),
        name="organization-audit-log",
    ),
    path(
        "organizations/<slug:org_slug>/access-review/",
        AccessReviewView.as_view(),
        name="organization-access-review",
    ),
    path(
        "projects/<int:project_id>/role-profiles/",
        project_role_profiles,
        name="project-role-profiles",
    ),
    path(
        "projects/<int:project_id>/role-profiles/<int:pk>/",
        project_role_profile_detail,
        name="project-role-profile-detail",
    ),
]
