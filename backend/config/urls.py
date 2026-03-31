"""
URL configuration for config project.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.authz.urls")),
    path("api/v1/", include("apps.organizations.urls")),
    path("api/v1/", include("apps.projects.urls")),
    path("api/v1/", include("apps.datasources.urls")),
    path("api/v1/", include("apps.catalog.urls")),
    path("api/v1/", include("apps.knowledge.urls")),
    path("api/v1/", include("apps.llm.urls")),
    path("api/v1/", include("apps.kpis.urls")),
    path("api/v1/", include("apps.sqldev.urls")),
    path("api/v1/", include("apps.agents_studio.urls")),
    path("api/v1/", include("apps.agents_workspace.urls")),
    path("api/v1/", include("apps.documentation.urls")),
    path("api/v1/", include("apps.origin_systems.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
