"""Origin systems API.

Two audiences, two permission levels:

* **Super users** manage the references themselves (create, rename, upload a
  logo, capture from a datasource, retire). Platform-level reference data —
  `IsSuperUser`, the same `is_superuser` gate Agents Studio already uses.
* **Everyone else** may only *list* them and assign one to a datasource they
  already have the rights to manage. The assignment endpoints therefore hang off
  the datasource and reuse the datasource's own project-role check, rather than
  inventing a second rule.
"""

from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from rest_framework import mixins, status, viewsets
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.datasources.models import DataSource

from .models import OriginSystem
from .serializers import OriginSystemSerializer, OriginSystemTableSerializer
from .services import import_documentation, match_report

# Assigning an origin system rewrites that datasource's catalogue, so both
# project-scoped views below sit in the Datasources module, not a looser one.


class IsSuperUser(BasePermission):
    message = "Only a super user can manage origin systems."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


class OriginSystemViewSet(viewsets.ModelViewSet):
    """List for everyone, write for super users only."""

    serializer_class = OriginSystemSerializer
    parser_classes = [MultiPartParser, FormParser]
    pagination_class = None

    def get_queryset(self):
        queryset = OriginSystem.objects.select_related("source_datasource").order_by("name")
        # A retired reference stays visible to super users (to reactivate or
        # inspect it) but disappears from the assignment picker.
        if not (self.request.user and self.request.user.is_superuser):
            queryset = queryset.filter(is_active=True)
        return queryset

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsSuperUser()]

    def perform_create(self, serializer):
        name = serializer.validated_data["name"]
        serializer.save(slug=self._unique_slug(name), created_by=self.request.user)

    def perform_update(self, serializer):
        name = serializer.validated_data.get("name")
        if name and name != serializer.instance.name:
            serializer.save(slug=self._unique_slug(name, exclude_pk=serializer.instance.pk))
        else:
            serializer.save()

    @staticmethod
    def _unique_slug(name, exclude_pk=None):
        base = slugify(name) or "origin-system"
        candidate = base
        index = 2
        while OriginSystem.objects.filter(slug=candidate).exclude(pk=exclude_pk).exists():
            candidate = f"{base}-{index}"
            index += 1
        return candidate


class CaptureSourceOptionsView(APIView):
    """GET /origin-systems/capture-sources/ — every datasource on the platform,
    labelled with its org and project, so a super user can pick the install to
    capture from. Deliberately lives here and is super-user-only rather than
    loosening the tenant-scoped datasources API: this is the one legitimate
    cross-organization read, and it exposes names only — no host, no credential.
    """

    permission_classes = (IsSuperUser,)

    def get(self, request):
        # Only datasources with documentation worth capturing. Two filters,
        # both about the same thing — offering a source that yields nothing is
        # offering a no-op, and on a real platform the empty ones (test
        # fixtures, abandoned connections, freshly introspected schemas)
        # vastly outnumber the useful ones and bury them in the picker.
        #
        # "Documented" means a table carries a `description` **or** an
        # `ai_description`: capture copies both, falling back to the AI text
        # when a human has not written one, so an install documented only by
        # the AI is still worth capturing — and the count shown to the user
        # must mean the same thing as the filter that hid the others.
        documented = ~Q(tables__description="") | ~Q(tables__ai_description="")
        datasources = (
            DataSource.objects.select_related("project__organization", "db_type")
            .annotate(
                table_count=Count("tables", distinct=True),
                documented_table_count=Count("tables", filter=documented, distinct=True),
            )
            .filter(documented_table_count__gt=0)
            # Richest catalogues first: the reference-worthy install is almost
            # always the most documented one.
            .order_by("-documented_table_count", "-table_count", "project__organization__name", "name")
        )
        return Response(
            [
                {
                    "id": datasource.id,
                    "name": datasource.name,
                    "db_type": datasource.db_type.name,
                    "project": datasource.project.name,
                    "organization": datasource.project.organization.name,
                    "table_count": datasource.table_count,
                    "documented_table_count": datasource.documented_table_count,
                }
                for datasource in datasources
            ]
        )


class OriginSystemLogoView(APIView):
    """GET /origin-systems/{pk}/logo/ — the logo bytes.

    Media is not reachable from the browser in this architecture: Traefik routes
    everything but `/ws` to the Next app, and the API's own absolute URLs point
    at `http://backend:8000`, an address only the BFF can resolve. So the image
    rides the BFF like every other backend byte (the same reasoning as
    `apiFetchBinaryBase64` for exports) — served here, proxied by a Next route
    handler that holds the session cookie.

    Any authenticated user may read it: logos appear in the assignment picker,
    which is not super-user territory.
    """

    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        origin_system = get_object_or_404(OriginSystem, pk=pk)
        if not origin_system.logo:
            raise Http404("This origin system has no logo.")
        return FileResponse(origin_system.logo.open("rb"))


class OriginSystemCaptureView(APIView):
    """POST /origin-systems/{pk}/capture/ — (re)capture the reference's content
    from a datasource's catalogue. Super users only."""

    permission_classes = (IsSuperUser,)

    def post(self, request, pk):
        origin_system = get_object_or_404(OriginSystem, pk=pk)
        datasource_id = request.data.get("datasource")
        if not datasource_id:
            return Response({"datasource": "This field is required."}, status=status.HTTP_400_BAD_REQUEST)
        datasource = get_object_or_404(DataSource, pk=datasource_id)

        origin_system.capture_from(datasource)
        return Response(OriginSystemSerializer(origin_system).data)


class OriginSystemTablesView(mixins.ListModelMixin, viewsets.GenericViewSet):
    """The reference's captured content — what a super user reviews after a
    capture, and what a curious user can inspect before assigning."""

    serializer_class = OriginSystemTableSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        origin_system = get_object_or_404(OriginSystem, pk=self.kwargs["pk"])
        return origin_system.tables.prefetch_related("columns")


class DataSourceScopedMixin:
    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(DataSource, pk=self.kwargs["pk"])
        return self._datasource

    def get_project(self):
        return self.get_datasource().project


class DataSourceOriginSystemMatchView(DataSourceScopedMixin, APIView):
    """GET /datasources/{pk}/origin-system-match/?origin_system=<id> — the
    dry run: what would match, and whether the choice looks wrong. Writes
    nothing, so the user can check before committing."""

    permission_classes = (HasModulePermission(Module.DATASOURCES),)

    def get(self, request, pk):
        datasource = self.get_datasource()
        self.check_object_permissions(request, datasource)
        origin_system_id = request.query_params.get("origin_system")
        if not origin_system_id:
            return Response({"origin_system": "This query parameter is required."}, status=status.HTTP_400_BAD_REQUEST)
        origin_system = get_object_or_404(OriginSystem, pk=origin_system_id)
        return Response(match_report(datasource, origin_system).as_dict())


class DataSourceOriginSystemAssignView(DataSourceScopedMixin, APIView):
    """POST /datasources/{pk}/origin-system/ — assign and import.
    DELETE — unassign (the imported documentation is left in place: it is now
    this catalogue's own text, and silently wiping it would be worse than
    leaving it)."""

    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # POST imports an origin system's documentation, rewriting the catalogue
    # from an external body of text — an execution. DELETE only detaches it,
    # which is an ordinary edit; hence the per-method map rather than a single
    # verb for the whole view.
    required_action_by_method = {"POST": Action.RUN}

    def post(self, request, pk):
        datasource = self.get_datasource()
        self.check_object_permissions(request, datasource)
        origin_system_id = request.data.get("origin_system")
        if not origin_system_id:
            return Response({"origin_system": "This field is required."}, status=status.HTTP_400_BAD_REQUEST)
        origin_system = get_object_or_404(OriginSystem, pk=origin_system_id, is_active=True)

        result = import_documentation(datasource, origin_system)
        return Response(result)

    def delete(self, request, pk):
        datasource = self.get_datasource()
        self.check_object_permissions(request, datasource)
        datasource.origin_system = None
        datasource.origin_system_version = None
        datasource.save(update_fields=["origin_system", "origin_system_version"])
        return Response(status=status.HTTP_204_NO_CONTENT)
