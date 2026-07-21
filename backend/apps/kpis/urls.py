from django.urls import path

from .views import (
    DocumentDetailViewSet,
    KpiDetailViewSet,
    KpiDomainViewSet,
    KpiLineageDetailView,
    ProjectDocumentsViewSet,
    ProjectKpisViewSet,
)

kpi_domains = KpiDomainViewSet.as_view({"get": "list"})
project_documents = ProjectDocumentsViewSet.as_view({"get": "list", "post": "create"})
document_detail = DocumentDetailViewSet.as_view({"get": "retrieve", "delete": "destroy"})
document_extract_text = DocumentDetailViewSet.as_view({"post": "extract_text"})
document_extract_kpis = DocumentDetailViewSet.as_view({"post": "extract_kpis"})
project_kpis = ProjectKpisViewSet.as_view({"get": "list", "post": "create"})
kpi_detail = KpiDetailViewSet.as_view({"get": "retrieve", "patch": "partial_update"})
kpi_lineage_suggestions = KpiDetailViewSet.as_view({"get": "lineage_suggestions"})
kpi_lineage_add = KpiDetailViewSet.as_view({"post": "add_lineage"})
kpi_resolve_duplicate = KpiDetailViewSet.as_view({"post": "resolve_duplicate"})
kpi_archive = KpiDetailViewSet.as_view({"post": "archive"})
kpi_unarchive = KpiDetailViewSet.as_view({"post": "unarchive"})

urlpatterns = [
    path("kpi-domains/", kpi_domains, name="kpi-domains"),
    path("projects/<int:project_id>/documents/", project_documents, name="project-documents"),
    path("documents/<int:pk>/", document_detail, name="document-detail"),
    path("documents/<int:pk>/extract-text/", document_extract_text, name="document-extract-text"),
    path("documents/<int:pk>/extract-kpis/", document_extract_kpis, name="document-extract-kpis"),
    path("projects/<int:project_id>/kpis/", project_kpis, name="project-kpis"),
    path("kpis/<int:pk>/", kpi_detail, name="kpi-detail"),
    path("kpis/<int:pk>/lineage-suggestions/", kpi_lineage_suggestions, name="kpi-lineage-suggestions"),
    path("kpis/<int:pk>/lineage/", kpi_lineage_add, name="kpi-lineage-add"),
    path("kpis/<int:pk>/resolve-duplicate/", kpi_resolve_duplicate, name="kpi-resolve-duplicate"),
    path("kpis/<int:pk>/archive/", kpi_archive, name="kpi-archive"),
    path("kpis/<int:pk>/unarchive/", kpi_unarchive, name="kpi-unarchive"),
    path("lineage/<int:pk>/", KpiLineageDetailView.as_view(), name="kpi-lineage-detail"),
]
