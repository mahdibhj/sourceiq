from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.catalog.models import DsTable
from apps.datasources.models import DataSource
from apps.organizations.mixins import OrganizationScopedQuerySetMixin

from .fetching import FetchFailed, validate_url
from .ingestion import content_type_for_filename
from .models import DocInsight, DsDocument
from .serializers import (
    DocInsightSerializer,
    DocumentTextSerializer,
    DocumentUploadSerializer,
    DocumentUrlSerializer,
    DsDocumentListSerializer,
    DsDocumentSerializer,
)
from .tasks import analyze_document as analyze_document_task
from .tasks import ingest_document as ingest_document_task


def _with_counts(queryset):
    return queryset.annotate(
        insight_count=Count("insights", distinct=True),
        pending_insight_count=Count(
            "insights", filter=Q(insights__status=DocInsight.Status.DRAFT), distinct=True
        ),
    )


class DataSourceScopedMixin:
    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(
                DataSource.objects.select_related("project"), pk=self.kwargs["datasource_id"]
            )
        return self._datasource

    def get_project(self):
        return self.get_datasource().project


class DocumentScopedMixin:
    def get_document(self):
        if not hasattr(self, "_document"):
            self._document = get_object_or_404(
                DsDocument.objects.select_related("datasource__project"), pk=self.kwargs["pk"]
            )
        return self._document

    def get_project(self):
        return self.get_document().datasource.project


class DataSourceDocumentsViewSet(
    DataSourceScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet
):
    """List documents attached to a datasource, and upload a new one."""

    serializer_class = DsDocumentListSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Uploading a document queues extraction *and* the analyst — the same
    # on-demand LLM work `run` gates everywhere else. Listing stays `view`.
    required_action_map = {"create": Action.RUN}
    pagination_class = None

    def get_queryset(self):
        return _with_counts(DsDocument.objects.filter(datasource=self.get_datasource()))

    def create(self, request, *args, **kwargs):
        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded = serializer.validated_data["file"]

        content_type = content_type_for_filename(uploaded.name)
        if not content_type:
            # Refuse at upload time rather than three seconds later in a
            # worker — a 400 the user sees while the file picker is still in
            # their head beats a `failed` row they have to go find.
            return Response(
                {
                    "detail": (
                        "Unsupported file type. Supported: PDF, Word, Excel, CSV, text, Markdown, "
                        "HTML, and images (PNG/JPEG/WebP/GIF)."
                    ),
                    "code": "unsupported_file_type",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        document = DsDocument.objects.create(
            datasource=self.get_datasource(),
            title=(serializer.validated_data.get("title") or uploaded.name)[:255],
            source_kind=DsDocument.SourceKind.FILE,
            file=uploaded,
            content_type=content_type,
            uploaded_by=request.user,
        )
        ingest_document_task.delay(document.id, triggered_by_id=request.user.id)
        return Response(DsDocumentSerializer(document).data, status=status.HTTP_201_CREATED)


class DataSourceDocumentFromUrlView(DataSourceScopedMixin, APIView):
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Fetches a URL of the caller's choosing and then runs the analyst on it.
    # Both halves are executions; the fetch is also the SSRF surface guarded by
    # `fetching.validate_url`.
    required_action = Action.RUN

    def post(self, request, datasource_id):
        serializer = DocumentUrlSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        url = serializer.validated_data["url"]

        # Validate synchronously so an unreachable or refused URL is a 400 the
        # user sees immediately, not a failed row discovered later. The worker
        # re-validates on every redirect hop regardless (fetching.py).
        try:
            validate_url(url)
        except FetchFailed as exc:
            return Response({"detail": str(exc), "code": "invalid_url"}, status=status.HTTP_400_BAD_REQUEST)

        document = DsDocument.objects.create(
            datasource=self.get_datasource(),
            title=(serializer.validated_data.get("title") or url)[:255],
            source_kind=DsDocument.SourceKind.URL,
            url=url,
            content_type=DsDocument.ContentType.HTML,
            uploaded_by=request.user,
        )
        ingest_document_task.delay(document.id, triggered_by_id=request.user.id)
        return Response(DsDocumentSerializer(document).data, status=status.HTTP_201_CREATED)


class DataSourceDocumentFromTextView(DataSourceScopedMixin, APIView):
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Queues the ingestion + analyst pipeline, i.e. LLM calls.
    required_action = Action.RUN

    def post(self, request, datasource_id):
        serializer = DocumentTextSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        document = DsDocument.objects.create(
            datasource=self.get_datasource(),
            title=serializer.validated_data["title"][:255],
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
            extracted_text=serializer.validated_data["text"],
            uploaded_by=request.user,
        )
        ingest_document_task.delay(document.id, triggered_by_id=request.user.id)
        return Response(DsDocumentSerializer(document).data, status=status.HTTP_201_CREATED)


class DsDocumentViewSet(
    DocumentScopedMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    # No OrganizationScopedQuerySetMixin here: `get_object` resolves the
    # document directly and HasModulePermission already 404s a non-member
    # before any of it is reachable — same shape as kpis' DocumentDetailViewSet.
    serializer_class = DsDocumentSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Renaming a document is an edit; re-running the analyst on it is not.
    required_action_map = {"reanalyze": Action.RUN}
    queryset = DsDocument.objects.select_related("datasource__project").prefetch_related("sections")

    def get_object(self):
        obj = self.get_document()
        self.check_object_permissions(self.request, obj)
        return obj

    def reanalyze(self, request, *args, **kwargs):
        """Re-runs the analyst. `refetch: true` re-reads the source first —
        the point of separating them is that re-reading a URL costs a network
        round trip and may pick up a changed page, which isn't always what
        "regenerate the insights" is meant to do."""
        document = self.get_object()
        provider = request.data.get("provider")
        if request.data.get("refetch"):
            ingest_document_task.delay(
                document.id, provider=provider, triggered_by_id=request.user.id, force=True
            )
        else:
            analyze_document_task.delay(document.id, provider=provider, triggered_by_id=request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)

    def insights(self, request, *args, **kwargs):
        document = self.get_object()
        queryset = document.insights.select_related("document", "section", "ds_table", "ds_column__ds_table")
        return Response(DocInsightSerializer(queryset, many=True).data)


class TableDocInsightsView(APIView):
    """Insights attached to one table — what the catalog's table tab shows as
    "N documented insights"."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_project(self):
        if not hasattr(self, "_project"):
            table = get_object_or_404(DsTable.objects.select_related("datasource__project"), pk=self.kwargs["pk"])
            self._table = table
            self._project = table.datasource.project
        return self._project

    def get(self, request, pk):
        self.get_project()
        queryset = (
            DocInsight.objects.filter(Q(ds_table=self._table) | Q(ds_column__ds_table=self._table))
            .exclude(status=DocInsight.Status.REJECTED)
            .select_related("document", "section", "ds_table", "ds_column__ds_table")
        )
        return Response(DocInsightSerializer(queryset, many=True).data)


class DocInsightViewSet(
    OrganizationScopedQuerySetMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Accept / edit / reject one insight. Accepting is a normal PATCH of
    `status`, exactly like accepting an `ai_description` in the catalog — no
    bespoke accept endpoint, so the review UI is entirely client-side against
    one verb."""

    serializer_class = DocInsightSerializer
    permission_classes = (HasModulePermission(Module.CATALOG),)
    organization_field = "document__datasource__project__organization"
    queryset = DocInsight.objects.select_related(
        "document__datasource__project", "section", "ds_table", "ds_column__ds_table"
    )

    def get_project(self):
        return self.get_object_for_permission().document.datasource.project

    def get_object_for_permission(self):
        if not hasattr(self, "_insight"):
            self._insight = get_object_or_404(self.queryset, pk=self.kwargs["pk"])
        return self._insight

    def perform_update(self, serializer):
        instance = serializer.instance
        new_status = serializer.validated_data.get("status", instance.status)
        reviewed = new_status != DocInsight.Status.DRAFT and new_status != instance.status
        serializer.save(
            **(
                {"reviewed_by": self.request.user, "reviewed_at": timezone.now()}
                if reviewed
                else {}
            )
        )
