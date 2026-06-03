from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AdHocConnectionTestView,
    ApiEndpointViewSet,
    DataSourceApiEndpointsViewSet,
    DataSourceViewSet,
    DBTypeViewSet,
    ProjectDataSourcesViewSet,
)

router = DefaultRouter()
router.register(r"db-types", DBTypeViewSet, basename="db-type")

project_datasources_list = ProjectDataSourcesViewSet.as_view({"get": "list", "post": "create"})
datasource_detail = DataSourceViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
datasource_test_connection = DataSourceViewSet.as_view({"post": "test_connection_action"})
datasource_api_endpoints = DataSourceApiEndpointsViewSet.as_view({"get": "list", "post": "create"})
datasource_api_endpoints_try = DataSourceApiEndpointsViewSet.as_view({"post": "try_endpoint"})
datasource_api_endpoints_bulk = DataSourceApiEndpointsViewSet.as_view({"post": "bulk_create"})
datasource_discover = DataSourceApiEndpointsViewSet.as_view({"post": "discover"})
api_endpoint_detail = ApiEndpointViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})

urlpatterns = [
    path("projects/<int:project_id>/datasources/", project_datasources_list, name="project-datasources"),
    path("datasources/test-connection/", AdHocConnectionTestView.as_view(), name="datasource-test-connection-adhoc"),
    path("datasources/<int:pk>/", datasource_detail, name="datasource-detail"),
    path("datasources/<int:pk>/test-connection/", datasource_test_connection, name="datasource-test-connection"),
    path("datasources/<int:datasource_id>/endpoints/", datasource_api_endpoints, name="datasource-api-endpoints"),
    path("datasources/<int:datasource_id>/endpoints/try/", datasource_api_endpoints_try, name="datasource-api-endpoints-try"),
    path(
        "datasources/<int:datasource_id>/endpoints/bulk-create/",
        datasource_api_endpoints_bulk,
        name="datasource-api-endpoints-bulk-create",
    ),
    path("datasources/<int:datasource_id>/discover/", datasource_discover, name="datasource-discover"),
    path("api-endpoints/<int:pk>/", api_endpoint_detail, name="api-endpoint-detail"),
] + router.urls
