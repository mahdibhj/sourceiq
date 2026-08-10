from django.urls import path

from .views import (
    DocExportDownloadView,
    DocSectionDetailViewSet,
    DocumentArchiveView,
    DocumentBuildView,
    DocumentDetailViewSet,
    DocumentDuplicateView,
    DocumentExportsView,
    DocumentPreviewView,
    DocumentSectionsOrderView,
    DocumentSectionsView,
    ProjectDocTemplatesView,
    ProjectDocThemesView,
    ProjectDocumentationCoverageView,
    ProjectDocumentsViewSet,
)

project_documents = ProjectDocumentsViewSet.as_view({"get": "list", "post": "create"})
document_detail = DocumentDetailViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "delete": "destroy"}
)
project_doc_templates = ProjectDocTemplatesView.as_view({"get": "list"})
project_doc_themes = ProjectDocThemesView.as_view({"get": "list"})
document_sections = DocumentSectionsView.as_view({"get": "list", "post": "create"})
doc_section_detail = DocSectionDetailViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "delete": "destroy"}
)

# NB: `projects/<id>/documents/` and `documents/<pk>/` are already owned by
# apps.kpis (DocResource — KPI source documents). This module's document
# resource is namespaced `doc-documents`, consistent with `doc-templates` /
# `doc-themes`, to avoid that collision.
urlpatterns = [
    path("projects/<int:project_id>/doc-documents/", project_documents, name="project-doc-documents"),
    path("projects/<int:project_id>/doc-templates/", project_doc_templates, name="project-doc-templates"),
    path("projects/<int:project_id>/doc-themes/", project_doc_themes, name="project-doc-themes"),
    path("doc-documents/<int:pk>/", document_detail, name="doc-document-detail"),
    path("doc-documents/<int:pk>/archive/", DocumentArchiveView.as_view(), name="doc-document-archive"),
    path("doc-documents/<int:pk>/duplicate/", DocumentDuplicateView.as_view(), name="doc-document-duplicate"),
    path("doc-documents/<int:pk>/build/", DocumentBuildView.as_view(), name="doc-document-build"),
    path("doc-documents/<int:pk>/preview/", DocumentPreviewView.as_view(), name="doc-document-preview"),
    path("doc-documents/<int:document_pk>/sections/", document_sections, name="document-sections"),
    path(
        "doc-documents/<int:document_pk>/sections/order/",
        DocumentSectionsOrderView.as_view(),
        name="document-sections-order",
    ),
    path("doc-sections/<int:pk>/", doc_section_detail, name="doc-section-detail"),
    path(
        "doc-documents/<int:pk>/exports/",
        DocumentExportsView.as_view({"get": "list", "post": "create"}),
        name="document-exports",
    ),
    path("doc-exports/<int:pk>/download/", DocExportDownloadView.as_view(), name="doc-export-download"),
    path(
        "projects/<int:project_id>/documentation-coverage/",
        ProjectDocumentationCoverageView.as_view(),
        name="documentation-coverage",
    ),
]
