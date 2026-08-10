"""Documentation Management — API views.

De-facto repo pattern (see kpis/agents_studio): ``HasModulePermission(Module.X)``
+ a ``get_project()`` on the view + a hand-written ``get_queryset()`` filtered by
project. GenericViewSet composed with just the mixins each endpoint exposes;
bespoke operations (duplicate) are a POST-only APIView wrapped in a transaction.
"""

from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.projects.models import Project

from .builder import build_snapshot, resolve_html
from .collectors import compute_coverage
from .models import BlockType, DocExport, DocSection, DocTemplate, DocTheme, Document
from .serializers import (
    DocExportSerializer,
    DocSectionSerializer,
    DocTemplateSerializer,
    DocThemeSerializer,
    DocumentListSerializer,
    DocumentSerializer,
)
from .tasks import render_export

_VALID_BLOCK_TYPES = set(BlockType.values)


# ---------------------------------------------------------------------------
# Scoping mixins
# ---------------------------------------------------------------------------
class ProjectScopedMixin:
    """Collection views — the project comes from the ``project_id`` URL kwarg."""

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project


class DocumentScopedMixin:
    """Detail views — the project is resolved through the document (flat pk)."""

    def get_document(self):
        if not hasattr(self, "_document"):
            self._document = get_object_or_404(
                Document.objects.select_related("project", "theme", "template", "current_snapshot"),
                pk=self.kwargs["pk"],
            )
        return self._document

    def get_project(self):  # HasModulePermission calls this
        return self.get_document().project


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _validate_refs_belong_to_project(project, template, theme):
    """A template/theme must be a built-in (project=None) or one of this
    project's own — never another project's."""
    for obj, label in ((template, "template"), (theme, "theme")):
        if obj is not None and obj.project_id not in (None, project.id):
            raise ValidationError({label: "Not available in this project."})


def _template_entry_title(entry, language):
    """A template entry's title for `language`.

    Two shapes are accepted. A plain string is a title as-is — what a
    user-defined template writes. A ``{"fr": ..., "en": ...}`` mapping is a
    per-language title, used by the built-in templates for `rich_text` sections
    whose heading ("Introduction", "Recommendations") is a real heading rather
    than a block default that `labels.default_title` could supply. Blank means
    "use the block's default", which is already language-aware.
    """
    title = entry.get("title")
    if isinstance(title, dict):
        return title.get(language) or title.get("en") or next(iter(title.values()), "")
    return title or ""


def _seed_sections_from_template(document, template):
    if not template or not template.structure:
        return
    sections = []
    for index, entry in enumerate(template.structure):
        block_type = entry.get("block_type")
        if block_type not in _VALID_BLOCK_TYPES:
            continue  # a stale/unknown block in the template is skipped, never fatal
        sections.append(
            DocSection(
                document=document,
                block_type=block_type,
                title=_template_entry_title(entry, document.language),
                ordinal_position=index,
                config=entry.get("config") or {},
            )
        )
    DocSection.objects.bulk_create(sections)


def _next_copy_title(project, title):
    existing = set(Document.objects.filter(project=project).values_list("title", flat=True))
    candidate = f"{title} (copy)"
    counter = 2
    while candidate in existing:
        candidate = f"{title} (copy {counter})"
        counter += 1
    return candidate


# ---------------------------------------------------------------------------
# Reference data (built-in globals + this project's clones)
# ---------------------------------------------------------------------------
class ProjectDocThemesView(ProjectScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = DocThemeSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    pagination_class = None

    def get_queryset(self):
        return DocTheme.objects.filter(Q(project=None) | Q(project=self.get_project())).order_by("-is_builtin", "name")


class ProjectDocTemplatesView(ProjectScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = DocTemplateSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    pagination_class = None

    def get_queryset(self):
        return DocTemplate.objects.filter(Q(project=None) | Q(project=self.get_project())).order_by("-is_builtin", "name")


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
class ProjectDocumentsViewSet(
    ProjectScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    pagination_class = None

    def get_serializer_class(self):
        return DocumentSerializer if self.action == "create" else DocumentListSerializer

    def get_queryset(self):
        # List excludes archived (spec §8).
        return (
            Document.objects.filter(project=self.get_project(), is_archived=False)
            .select_related("theme", "template", "current_snapshot")
            .prefetch_related("sections")
            .order_by("-updated_at")
        )

    def perform_create(self, serializer):
        project = self.get_project()
        template = serializer.validated_data.get("template")
        theme = serializer.validated_data.get("theme")
        _validate_refs_belong_to_project(project, template, theme)
        try:
            with transaction.atomic():
                document = serializer.save(project=project, created_by=self.request.user)
                _seed_sections_from_template(document, template)
        except IntegrityError:
            raise ValidationError({"title": "A document with this title already exists in this project."})


class DocumentDetailViewSet(
    DocumentScopedMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = DocumentSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def get_queryset(self):
        return Document.objects.select_related("project", "theme", "template", "current_snapshot").prefetch_related(
            "sections"
        )

    def get_object(self):
        obj = self.get_document()
        self.check_object_permissions(self.request, obj)
        return obj

    def perform_update(self, serializer):
        document = self.get_object()
        template = serializer.validated_data.get("template", document.template)
        theme = serializer.validated_data.get("theme", document.theme)
        _validate_refs_belong_to_project(document.project, template, theme)
        try:
            serializer.save()
        except IntegrityError:
            raise ValidationError({"title": "A document with this title already exists in this project."})

    def perform_destroy(self, instance):
        """A real, permanent delete (archiving is its own action below; both
        are offered side by side).

        Cascades through `DocSection`/`DocSnapshot`/`DocExport` by FK, but a
        `FileField` row going away does **not** remove the file it points at —
        Django stopped doing that deliberately. So the rendered PDFs/HTMLs are
        deleted explicitly first, or they would linger in media/ forever with
        nothing left in the database pointing at them.
        """
        exports = list(
            DocExport.objects.filter(snapshot__document=instance).exclude(file="").only("file")
        )
        with transaction.atomic():
            instance.delete()
        for export in exports:
            # After the commit and outside the transaction: a storage failure
            # must not resurrect a document the user was told is gone.
            try:
                export.file.storage.delete(export.file.name)
            except Exception:  # noqa: BLE001 — best effort; an orphan file is not a user-facing error
                pass


class DocumentArchiveView(DocumentScopedMixin, APIView):
    """Archive (soft-delete), separate from `DELETE` so the two live side by
    side: archiving hides a document and is reversible in the database,
    deleting is permanent."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def post(self, request, *args, **kwargs):
        document = self.get_document()
        document.is_archived = True
        document.archived_at = timezone.now()
        document.status = Document.Status.ARCHIVED
        document.save(update_fields=["is_archived", "archived_at", "status", "updated_at"])
        return Response(DocumentSerializer(document).data)


class DocumentDuplicateView(DocumentScopedMixin, APIView):
    """Deep clone (sections included), always in draft — same posture as
    WorkflowDuplicateView (spec §8)."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def post(self, request, *args, **kwargs):
        source = self.get_document()
        with transaction.atomic():
            duplicate = Document.objects.create(
                project=source.project,
                template=source.template,
                theme=source.theme,
                title=_next_copy_title(source.project, source.title),
                subtitle=source.subtitle,
                audience=source.audience,
                language=source.language,
                status=Document.Status.DRAFT,
                created_by=request.user,
            )
            # Two passes so one-level sub-sections keep their parent link.
            id_map = {}
            source_sections = list(source.sections.all().order_by("ordinal_position", "id"))
            for section in source_sections:
                if section.parent_section_id is None:
                    id_map[section.id] = DocSection.objects.create(
                        document=duplicate,
                        block_type=section.block_type,
                        title=section.title,
                        ordinal_position=section.ordinal_position,
                        config=section.config,
                        body_markdown=section.body_markdown,
                        is_included=section.is_included,
                    )
            for section in source_sections:
                if section.parent_section_id is not None:
                    DocSection.objects.create(
                        document=duplicate,
                        parent_section=id_map.get(section.parent_section_id),
                        block_type=section.block_type,
                        title=section.title,
                        ordinal_position=section.ordinal_position,
                        config=section.config,
                        body_markdown=section.body_markdown,
                        is_included=section.is_included,
                    )
        return Response(DocumentSerializer(duplicate).data, status=status.HTTP_201_CREATED)


class DocumentBuildView(DocumentScopedMixin, APIView):
    """Resolve every block -> a new immutable DocSnapshot, bump the version, and
    point the document at it (spec §8)."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    # Building freezes an immutable snapshot and bumps the document's version:
    # it is the act that makes a version official, which is `approve`, not
    # `edit`. This is what lets a `reviewer` publish without being able to
    # rewrite a block (ROLES_AND_PERMISSIONS.md).
    required_action = Action.APPROVE

    def post(self, request, *args, **kwargs):
        document = self.get_document()
        build_snapshot(document, user=request.user)
        document.refresh_from_db()
        return Response(DocumentSerializer(document).data)


class DocumentPreviewView(DocumentScopedMixin, APIView):
    """HTML of the current snapshot. ``?live=1`` resolves on the fly without
    persisting — the preview while editing (spec §8). Returns raw HTML (the
    frontend drops it into an iframe srcDoc)."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def get(self, request, *args, **kwargs):
        document = self.get_document()
        if request.query_params.get("live") == "1":
            html = resolve_html(document)
        elif document.current_snapshot_id:
            html = document.current_snapshot.html
        else:
            html = resolve_html(document)  # never built yet — show a live preview
        return HttpResponse(html, content_type="text/html; charset=utf-8")


class ProjectDocumentationCoverageView(ProjectScopedMixin, APIView):
    """Documentation completeness score for the badge/guard-rail (spec §5)."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def get(self, request, *args, **kwargs):
        return Response(compute_coverage(self.get_project()))


# ---------------------------------------------------------------------------
# Sections (editor)
# ---------------------------------------------------------------------------
class DocumentByPkMixin:
    """Collection/order views nested under a document via ``document_pk``."""

    def get_document(self):
        if not hasattr(self, "_document"):
            self._document = get_object_or_404(
                Document.objects.select_related("project"), pk=self.kwargs["document_pk"]
            )
        return self._document

    def get_project(self):
        return self.get_document().project


class DocumentSectionsView(DocumentByPkMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = DocSectionSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    pagination_class = None

    def get_queryset(self):
        return self.get_document().sections.all()

    def perform_create(self, serializer):
        document = self.get_document()
        # New blocks are appended; positioning is done via the reorder endpoint.
        last = document.sections.aggregate(m=Max("ordinal_position"))["m"]
        ordinal = (last + 1) if last is not None else 0
        serializer.save(document=document, ordinal_position=ordinal)


class DocSectionDetailViewSet(
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    serializer_class = DocSectionSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def get_section(self):
        if not hasattr(self, "_section"):
            self._section = get_object_or_404(
                DocSection.objects.select_related("document__project"), pk=self.kwargs["pk"]
            )
        return self._section

    def get_project(self):
        return self.get_section().document.project

    def get_object(self):
        obj = self.get_section()
        self.check_object_permissions(self.request, obj)
        return obj


class DocumentSectionsOrderView(DocumentByPkMixin, APIView):
    """Bulk reorder — a transactional full replacement, same logic as the
    Agents Studio graph save (spec §8)."""

    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def put(self, request, *args, **kwargs):
        document = self.get_document()
        order = request.data.get("order", [])
        existing = set(document.sections.values_list("id", flat=True))
        if set(order) != existing:
            raise ValidationError({"order": "Must list exactly the document's current section ids."})
        with transaction.atomic():
            for position, section_id in enumerate(order):
                DocSection.objects.filter(id=section_id, document=document).update(ordinal_position=position)
        sections = document.sections.all()
        return Response(DocSectionSerializer(sections, many=True).data)


# ---------------------------------------------------------------------------
# Exports (always Celery; status polled — spec §6)
# ---------------------------------------------------------------------------
# Markdown is the one Format choice with no renderer behind it yet — the guard
# stays so an unrenderable format is a clean 400 rather than a Celery task that
# fails after the fact.
_SUPPORTED_EXPORT_FORMATS = (DocExport.Format.PDF, DocExport.Format.DOCX, DocExport.Format.HTML)


class DocumentExportsView(DocumentScopedMixin, mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = DocExportSerializer
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)
    # Rendering a PDF/DOCX runs WeasyPrint and python-docx over the snapshot —
    # the costliest, most exposed export path, so it needs `run`. Listing past
    # exports stays `view`.
    required_action_map = {"create": Action.RUN}
    pagination_class = None

    def get_queryset(self):
        return DocExport.objects.filter(snapshot__document=self.get_document()).order_by("-created_at")

    def create(self, request, *args, **kwargs):
        document = self.get_document()
        fmt = request.data.get("format")
        if fmt not in _SUPPORTED_EXPORT_FORMATS:
            raise ValidationError({"format": "Only 'pdf', 'docx' and 'html' exports are available yet."})
        # Exporting an unbuilt document builds a snapshot first — you always
        # export a frozen snapshot, never a live document (spec §2).
        if not document.current_snapshot_id:
            build_snapshot(document, user=request.user)
            document.refresh_from_db()
        export = DocExport.objects.create(
            snapshot=document.current_snapshot, format=fmt, requested_by=request.user
        )
        render_export.delay(export.id)
        return Response(DocExportSerializer(export).data, status=status.HTTP_202_ACCEPTED)


class DocExportDownloadView(APIView):
    permission_classes = (HasModulePermission(Module.DOCUMENTATION),)

    def get_export(self):
        if not hasattr(self, "_export"):
            self._export = get_object_or_404(
                DocExport.objects.select_related("snapshot__document__project"), pk=self.kwargs["pk"]
            )
        return self._export

    def get_project(self):
        return self.get_export().snapshot.document.project

    def get(self, request, *args, **kwargs):
        export = self.get_export()
        if export.status != DocExport.Status.READY or not export.file:
            raise ValidationError({"detail": "Export is not ready."})
        return FileResponse(
            export.file.open("rb"), as_attachment=True, filename=export.file.name.split("/")[-1]
        )
