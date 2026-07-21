import mimetypes

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.catalog.models import DsColumn
from apps.projects.models import Project

from .lineage_mapper import suggest_lineage
from .models import DocResource, KpiDomain, KpiMetricLineage, ProjectKpi
from .serializers import (
    DocResourceListSerializer,
    DocResourceSerializer,
    KpiDomainSerializer,
    KpiMetricLineageSerializer,
    ProjectKpiListSerializer,
    ProjectKpiSerializer,
)
from .tasks import extract_document_text as extract_document_text_task
from .tasks import extract_kpis as extract_kpis_task

_FILE_TYPE_BY_EXTENSION = {
    ".doc": DocResource.FileType.WORD,
    ".docx": DocResource.FileType.WORD,
    ".pdf": DocResource.FileType.PDF,
    ".xls": DocResource.FileType.EXCEL,
    ".xlsx": DocResource.FileType.EXCEL,
}


class KpiDomainViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Read-only for now — KpiDomain is platform-wide (no project/org FK in the
    fixed schema), so exposing public creation risks one org's custom domain
    polluting every other project's picker. New domains go through /admin/
    until a real per-org scoping need shows up."""

    serializer_class = KpiDomainSerializer
    # Inherits DEFAULT_PERMISSION_CLASSES (IsAuthenticated). It used to be an
    # empty tuple — read-only and platform-wide, so it looked harmless, but it
    # was the only endpoint in the API answering an unauthenticated caller
    # (docs/SECURITY_REVIEW.md C-07). The list is not
    # secret, yet an open endpoint is an open endpoint: it confirms the stack
    # and gives a free target for anything unauthenticated.
    pagination_class = None

    def get_queryset(self):
        return KpiDomain.objects.all().order_by("name")


class ProjectScopedMixin:
    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class DocumentScopedMixin:
    def get_document(self):
        if not hasattr(self, "_document"):
            self._document = get_object_or_404(
                DocResource.objects.select_related("project"), pk=self.kwargs["pk"]
            )
        return self._document

    def get_project(self):
        return self.get_document().project


class KpiScopedMixin:
    def get_kpi(self):
        if not hasattr(self, "_kpi"):
            self._kpi = get_object_or_404(
                ProjectKpi.objects.select_related("project").prefetch_related("lineage"), pk=self.kwargs["pk"]
            )
        return self._kpi

    def get_project(self):
        return self.get_kpi().project


class ProjectDocumentsViewSet(
    ProjectScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    permission_classes = (HasModulePermission(Module.KPIS),)
    pagination_class = None

    def get_serializer_class(self):
        return DocResourceSerializer if self.action == "create" else DocResourceListSerializer

    def get_queryset(self):
        return DocResource.objects.filter(project=self.get_project()).order_by("-uploaded_at")

    def perform_create(self, serializer):
        uploaded_file = serializer.validated_data.get("file")
        extension = "." + uploaded_file.name.rsplit(".", 1)[-1].lower() if "." in uploaded_file.name else ""
        file_type = _FILE_TYPE_BY_EXTENSION.get(extension)
        if not file_type:
            guessed, _ = mimetypes.guess_type(uploaded_file.name)
            file_type = DocResource.FileType.PDF if guessed == "application/pdf" else DocResource.FileType.WORD
        doc_resource = serializer.save(project=self.get_project(), file_type=file_type, uploaded_by=self.request.user)
        extract_document_text_task.delay(doc_resource.id)


class DocumentDetailViewSet(
    DocumentScopedMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = DocResourceSerializer
    permission_classes = (HasModulePermission(Module.KPIS),)
    # Deleting a source document is an edit; running the text extractor or the
    # KPI Extractor over it is an execution (LLM, billed).
    required_action_map = {"extract_text": Action.RUN, "extract_kpis": Action.RUN}

    def get_queryset(self):
        return DocResource.objects.select_related("project")

    def get_object(self):
        obj = self.get_document()
        self.check_object_permissions(self.request, obj)
        return obj

    def extract_text(self, request, *args, **kwargs):
        document = self.get_object()
        extract_document_text_task.delay(document.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)

    def extract_kpis(self, request, *args, **kwargs):
        document = self.get_object()
        if document.extraction_status != DocResource.ExtractionStatus.DONE:
            return Response(
                {"detail": "Document text hasn't been successfully extracted yet.", "code": "extraction_not_done"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        provider = request.data.get("provider")
        extract_kpis_task.delay(document.id, provider, request.user.id)
        return Response({"status": "queued"}, status=status.HTTP_202_ACCEPTED)


class ProjectKpisViewSet(
    ProjectScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    """List/create KPIs. Archived KPIs (KPI_PROCESSING.md) are excluded by
    default — they're meant to be inaccessible in normal use, not deleted, so
    they're never in this default list; pass ?archived=true for the dedicated
    "Archived" view instead, which shows only archived rows."""

    permission_classes = (HasModulePermission(Module.KPIS),)
    pagination_class = None

    def get_serializer_class(self):
        return ProjectKpiSerializer if self.action == "create" else ProjectKpiListSerializer

    def get_queryset(self):
        qs = (
            ProjectKpi.objects.filter(project=self.get_project())
            .select_related("domain", "doc_resource", "duplicate_of")
            .order_by("domain__name", "name")
        )
        want_archived = self.request.query_params.get("archived") == "true"
        return qs.filter(is_archived=want_archived)

    def perform_create(self, serializer):
        serializer.save(project=self.get_project(), created_by=self.request.user)


class KpiDetailViewSet(KpiScopedMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = ProjectKpiSerializer
    permission_classes = (HasModulePermission(Module.KPIS),)
    # Asking the lineage mapper for suggestions is an LLM call. Note what is
    # *not* here: validating a KPI is a PATCH of `status` on this same
    # endpoint, so it cannot carry `approve` without splitting the route — see
    # the note in ROLES_AND_PERMISSIONS.md1 on where the verb has no anchor.
    required_action_map = {"lineage_suggestions": Action.RUN}

    def get_queryset(self):
        return ProjectKpi.objects.select_related(
            "project", "domain", "doc_resource", "duplicate_of"
        ).prefetch_related("lineage")

    def get_object(self):
        obj = self.get_kpi()
        self.check_object_permissions(self.request, obj)
        # An archived KPI is inaccessible everywhere except the two actions
        # that read/flip its own archived state — matches KPI_PROCESSING.md
        # §13's "hidden, not deleted" design. archive/unarchive do their own
        # is_archived check and reply with a clean 400, so they're exempted
        # here rather than surfacing as a bare, unexplained 404.
        if obj.is_archived and self.action not in ("archive", "unarchive"):
            raise Http404
        return obj

    def lineage_suggestions(self, request, *args, **kwargs):
        kpi = self.get_object()
        provider = request.query_params.get("provider")
        try:
            result = suggest_lineage(kpi, provider=provider, triggered_by=request.user)
        except Exception as exc:
            return Response(
                {"detail": str(exc), "code": "lineage_suggestion_failed"}, status=status.HTTP_502_BAD_GATEWAY
            )
        return Response(result)

    def add_lineage(self, request, *args, **kwargs):
        kpi = self.get_object()
        rows = request.data if isinstance(request.data, list) else [request.data]
        created = []
        errors = []
        for index, row in enumerate(rows):
            ds_column = get_object_or_404(
                DsColumn.objects.filter(ds_table__datasource__project=kpi.project), pk=row.get("ds_column")
            )
            serializer = KpiMetricLineageSerializer(
                data={
                    "ds_column": ds_column.id,
                    "role": row.get("role"),
                    "aggregation": row.get("aggregation", "none"),
                }
            )
            if serializer.is_valid():
                obj = serializer.save(kpi=kpi)
                created.append(KpiMetricLineageSerializer(obj).data)
            else:
                errors.append({"index": index, "errors": serializer.errors})
        response_status = status.HTTP_201_CREATED if created else status.HTTP_400_BAD_REQUEST
        return Response({"created": created, "errors": errors}, status=response_status)

    def resolve_duplicate(self, request, *args, **kwargs):
        kpi = self.get_object()
        action = request.data.get("action")
        if action == "accept_new":
            kpi.duplicate_of = None
            kpi.save(update_fields=["duplicate_of"])
        elif action in ("discard", "merge"):
            # "merge" keeps the existing KPI it duplicates and discards this new
            # candidate; a true multi-document merge (preserving both
            # doc_resource references) isn't supported by the current
            # single-FK schema — see KPI_PROCESSING.md.
            kpi.delete()
        else:
            return Response(
                {"detail": "action must be one of: accept_new, merge, discard.", "code": "action_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"status": "ok"})

    def archive(self, request, *args, **kwargs):
        kpi = self.get_object()
        if kpi.is_archived:
            return Response(
                {"detail": "This KPI is already archived.", "code": "already_archived"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        kpi.is_archived = True
        kpi.archived_at = timezone.now()
        kpi.save(update_fields=["is_archived", "archived_at"])
        return Response(self.get_serializer(kpi).data)

    def unarchive(self, request, *args, **kwargs):
        kpi = self.get_object()
        if not kpi.is_archived:
            return Response(
                {"detail": "This KPI is not archived.", "code": "not_archived"}, status=status.HTTP_400_BAD_REQUEST
            )
        kpi.is_archived = False
        kpi.archived_at = None
        kpi.save(update_fields=["is_archived", "archived_at"])
        return Response(self.get_serializer(kpi).data)


class KpiLineageDetailView(APIView):
    permission_classes = (HasModulePermission(Module.KPIS),)

    def get_lineage(self):
        if not hasattr(self, "_lineage"):
            self._lineage = get_object_or_404(
                KpiMetricLineage.objects.select_related("kpi__project"), pk=self.kwargs["pk"]
            )
        return self._lineage

    def get_project(self):
        return self.get_lineage().kpi.project

    def delete(self, request, *args, **kwargs):
        lineage = self.get_lineage()
        self.check_object_permissions(request, lineage)
        lineage.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
