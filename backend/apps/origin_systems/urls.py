from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    CaptureSourceOptionsView,
    DataSourceOriginSystemAssignView,
    DataSourceOriginSystemMatchView,
    OriginSystemCaptureView,
    OriginSystemLogoView,
    OriginSystemTablesView,
    OriginSystemViewSet,
)

router = DefaultRouter()
router.register(r"origin-systems", OriginSystemViewSet, basename="origin-system")

origin_system_tables = OriginSystemTablesView.as_view({"get": "list"})

urlpatterns = [
    path("origin-systems/capture-sources/", CaptureSourceOptionsView.as_view(), name="origin-system-capture-sources"),
    path("origin-systems/<int:pk>/capture/", OriginSystemCaptureView.as_view(), name="origin-system-capture"),
    path("origin-systems/<int:pk>/logo/", OriginSystemLogoView.as_view(), name="origin-system-logo"),
    path("origin-systems/<int:pk>/tables/", origin_system_tables, name="origin-system-tables"),
    # Assignment hangs off the datasource: it is an operation on that
    # datasource's catalogue, and reuses its project-role permission.
    path(
        "datasources/<int:pk>/origin-system-match/",
        DataSourceOriginSystemMatchView.as_view(),
        name="datasource-origin-system-match",
    ),
    path(
        "datasources/<int:pk>/origin-system/",
        DataSourceOriginSystemAssignView.as_view(),
        name="datasource-origin-system",
    ),
] + router.urls
