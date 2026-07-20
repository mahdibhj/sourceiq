from django.urls import path

from .views import (
    DataSourceDocumentFromTextView,
    DataSourceDocumentFromUrlView,
    DataSourceDocumentsViewSet,
    DocInsightViewSet,
    DsDocumentViewSet,
    TableDocInsightsView,
)

datasource_documents = DataSourceDocumentsViewSet.as_view({"get": "list", "post": "create"})
document_detail = DsDocumentViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
document_reanalyze = DsDocumentViewSet.as_view({"post": "reanalyze"})
document_insights = DsDocumentViewSet.as_view({"get": "insights"})
insight_detail = DocInsightViewSet.as_view({"patch": "partial_update", "delete": "destroy"})

urlpatterns = [
    path(
        "datasources/<int:datasource_id>/documents/",
        datasource_documents,
        name="datasource-documents",
    ),
    path(
        "datasources/<int:datasource_id>/documents/from-url/",
        DataSourceDocumentFromUrlView.as_view(),
        name="datasource-documents-from-url",
    ),
    path(
        "datasources/<int:datasource_id>/documents/from-text/",
        DataSourceDocumentFromTextView.as_view(),
        name="datasource-documents-from-text",
    ),
    # `ds-documents/` rather than `documents/`: apps.kpis already owns
    # /documents/{id}/ for project-level business documents.
    path("ds-documents/<int:pk>/", document_detail, name="ds-document-detail"),
    path("ds-documents/<int:pk>/reanalyze/", document_reanalyze, name="ds-document-reanalyze"),
    path("ds-documents/<int:pk>/insights/", document_insights, name="ds-document-insights"),
    path("tables/<int:pk>/doc-insights/", TableDocInsightsView.as_view(), name="table-doc-insights"),
    path("doc-insights/<int:pk>/", insight_detail, name="doc-insight-detail"),
]
