import logging
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission
from apps.projects.models import Project

from .api import limits
from .api.http import ApiRequestError, resolve_allowed
from .connectors import get_connector, test_connection
from .models import ApiConnection, ApiEndpoint, DataSource, DBType
from .net_guard import BlockedTarget, validate_target_host
from .serializers import (
    AdHocConnectionTestSerializer,
    ApiEndpointProposalSerializer,
    ApiEndpointSerializer,
    DataSourceSerializer,
    DBTypeSerializer,
)

logger = logging.getLogger(__name__)


class DBTypeViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = DBType.objects.filter(is_active=True).order_by("name")
    serializer_class = DBTypeSerializer
    permission_classes = (IsAuthenticated,)


class AdHocConnectionTestView(APIView):
    """Tests connection fields before a DataSource is ever saved — mounted at
    /datasources/test-connection/.

    The one endpoint that opens an outbound connection to a host chosen by the
    caller, with nothing persisted to audit afterwards. Four things bound it
    (docs/SECURITY_REVIEW.md C-04):

    1. a `project` is required, and the caller must hold a management role on
       it — a viewer, or a member of another organization, gets nothing;
    2. the host must resolve publicly (`net_guard`), so it can't be pointed at
       the internal network;
    3. a `connection_test` throttle scope caps the attempt rate;
    4. failures answer with a generic message, the real one going to the
       server log. The driver's text names versions, hostnames and topology,
       which is precisely what turns a failed test into a scan result.
    """

    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Not `edit`: nothing is written. What this endpoint does is *execute*
    # something outbound and billable in risk terms, which is exactly what the
    # `run` verb is for (ROLES_AND_PERMISSIONS.md).
    required_action = Action.RUN
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "connection_test"

    def get_project(self):
        """Resolved from the body for `HasModulePermission`, which runs before the
        serializer. A missing or non-numeric id is a 404, not a 400: the
        permission layer answers before anything is validated, and this
        endpoint should never distinguish "no such project" from "not yours"
        (the project-scoping convention of BACKEND_ARCHITECTURE.md)."""
        if not hasattr(self, "_project"):
            try:
                project_id = int(self.request.data.get("project"))
            except (TypeError, ValueError):
                raise Http404
            self._project = get_object_or_404(Project, pk=project_id)
        return self._project

    def post(self, request):
        serializer = AdHocConnectionTestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["db_type"].kind == DBType.Kind.API:
            return self._test_api(data)

        try:
            validate_target_host(data["host"], data["port"])
        except BlockedTarget as exc:
            return Response({"ok": False, "message": str(exc)}, status=status.HTTP_200_OK)

        probe = SimpleNamespace(
            db_type=data["db_type"],
            host=data["host"],
            port=data["port"],
            database_name=data["database_name"],
            username=data["username"],
            password_encrypted=data["password"],
        )
        ok, message = test_connection(probe)
        if ok:
            return Response({"ok": True, "message": message}, status=status.HTTP_200_OK)

        logger.warning(
            "Ad hoc connection test failed for project %s, host %s:%s — %s",
            self.get_project().pk,
            data["host"],
            data["port"],
            message,
        )
        return Response(
            {
                "ok": False,
                "message": (
                    "Could not connect with these settings. Check the host, port, database and credentials — "
                    "the server log has the driver's own message."
                ),
            },
            status=status.HTTP_200_OK,
        )

    def _test_api(self, data):
        """Same four bounds as the SQL path. The host guard runs first and
        its refusal is the one message returned verbatim (it says nothing
        about the target the caller didn't already type); the client re-checks
        every request anyway. Any other failure answers generically."""
        connection = ApiConnection(**data["api_connection"])
        parts = urlsplit(connection.base_url)
        try:
            resolve_allowed(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
        except ApiRequestError as exc:
            return Response({"ok": False, "message": str(exc)}, status=status.HTTP_200_OK)

        probe = SimpleNamespace(db_type=data["db_type"], api_connection=connection)
        ok, message = test_connection(probe)
        if ok:
            return Response({"ok": True, "message": message}, status=status.HTTP_200_OK)

        logger.warning(
            "Ad hoc API connection test failed for project %s, %s — %s",
            self.get_project().pk,
            parts.hostname,
            message,
        )
        return Response(
            {
                "ok": False,
                "message": (
                    "Could not reach this API with these settings. Check the URL, the authentication and the "
                    "certificate — the server log has the detailed reason."
                ),
            },
            status=status.HTTP_200_OK,
        )


# The fields that make up a connection: where the platform connects and
# with what. `manage` guards them, not `edit` (ROLES_AND_PERMISSIONS.md,
# "manage garde ce qui touche un secret") — changing the host or the base URL
# while the stored secret stays would send that secret wherever the new value
# points on the next connection test, so the address is as sensitive as the
# secret itself.
SQL_CONNECTION_FIELDS = ("host", "port", "database_name", "schema_name", "username")


def _same(new, current):
    """Compares a request value with the stored one the way the serializer
    would store it: blanks and None alike, numbers as text, a URL without its
    trailing slash."""
    def norm(value):
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return value
        return str(value).strip().rstrip("/")

    return norm(new) == norm(current)


def touches_connection(data, datasource):
    """Whether a write changes the connection — a secret, or where and how
    the platform connects. Unchanged values sent back by a form don't count,
    so a user without `manage` can still rename a datasource or change its AI
    data exposure from the same drawer."""
    if data.get("password"):
        return True
    if "db_type_id" in data and not _same(data["db_type_id"], datasource.db_type_id):
        return True
    if any(field in data and not _same(data[field], getattr(datasource, field)) for field in SQL_CONNECTION_FIELDS):
        return True
    connection = data.get("api_connection")
    if isinstance(connection, dict):
        if connection.get("auth_secret"):
            return True
        stored = getattr(datasource, "api_connection", None)
        if stored is None:
            return True
        return any(
            not _same(value, getattr(stored, field, None))
            for field, value in connection.items()
            if field != "auth_secret"
        )
    return False


class ProjectDataSourcesViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """List/create datasources within a project — mounted at
    /projects/{project_id}/datasources/. Creating one defines a connection
    and its secret: `manage` (listing stays `view`)."""

    serializer_class = DataSourceSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    required_write_action = Action.MANAGE

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def get_queryset(self):
        return (
            DataSource.objects.filter(project=self.get_project())
            .select_related("db_type", "api_connection")
            .order_by("name")
        )

    def perform_create(self, serializer):
        serializer.save(project=self.get_project(), created_by=self.request.user)


class DataSourceViewSet(
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """Retrieve/update/delete a single datasource by id, plus a test-connection
    action — mounted at /datasources/{pk}/."""

    serializer_class = DataSourceSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)

    @property
    def required_action(self):
        """`manage` for an update that changes the connection
        (`touches_connection`), the method's default otherwise — renaming or
        setting the AI data exposure stays an `edit`. Read by the permission
        class before the view runs; request-dependent, hence a property."""
        request = getattr(self, "request", None)
        if request is not None and request.method in ("PATCH", "PUT") and "pk" in self.kwargs:
            if touches_connection(request.data, self.get_datasource()):
                return Action.MANAGE
        return None

    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(
                DataSource.objects.select_related("db_type", "project", "api_connection"), pk=self.kwargs["pk"]
            )
        return self._datasource

    def get_project(self):
        return self.get_datasource().project

    def get_object(self):
        obj = self.get_datasource()
        self.check_object_permissions(self.request, obj)
        return obj

    def test_connection_action(self, request, *args, **kwargs):
        datasource = self.get_object()
        ok, message = test_connection(datasource)
        datasource.connection_status = (
            DataSource.ConnectionStatus.OK if ok else DataSource.ConnectionStatus.FAILED
        )
        datasource.save(update_fields=["connection_status"])
        serializer = self.get_serializer(datasource)
        # Always 200: a failed connection test is a normal, successfully-reported
        # outcome, not an API error — the frontend distinguishes success/failure via
        # the `ok` field, not the HTTP status.
        return Response({"ok": ok, "message": message, "datasource": serializer.data}, status=status.HTTP_200_OK)


class DataSourceApiEndpointsViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """An API datasource's endpoints — mounted at
    /datasources/{datasource_id}/endpoints/ (API_DATASOURCES.md), plus
    discovery: `discover` and `try_endpoint` call the API and change nothing
    (the `run` verb, and the same throttle as the ad hoc connection test,
    since a spec URL is one more host the caller chooses); `bulk_create`
    saves the proposals the user kept (`edit`, like any endpoint)."""

    serializer_class = ApiEndpointSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)
    # Unpaginated: the Endpoints panel shows them all, and an OData service
    # easily has more than a page's worth.
    pagination_class = None
    required_action_map = {"discover": Action.RUN, "try_endpoint": Action.RUN, "bulk_create": Action.EDIT}
    _OUTBOUND_ACTIONS = ("discover", "try_endpoint")

    def get_throttles(self):
        if self.action in self._OUTBOUND_ACTIONS:
            self.throttle_scope = "connection_test"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get_datasource(self):
        if not hasattr(self, "_datasource"):
            self._datasource = get_object_or_404(
                DataSource.objects.select_related("db_type", "project"), pk=self.kwargs["datasource_id"]
            )
        return self._datasource

    def get_project(self):
        return self.get_datasource().project

    def get_queryset(self):
        return ApiEndpoint.objects.filter(datasource=self.get_datasource()).prefetch_related("table_bindings__ds_table")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "datasource": self.get_datasource()}

    def _api_connector(self):
        datasource = self.get_datasource()
        if datasource.db_type.kind != DBType.Kind.API:
            raise serializers.ValidationError("Endpoints only exist on an API datasource.")
        return get_connector(datasource)

    def discover(self, request, *args, **kwargs):
        """OData: proposals from $metadata. REST: from an OpenAPI 3 document,
        given as `{"url": …}` or uploaded as `document`. Nothing is created."""
        # Imported here, not at module level: discovery pulls in defusedxml and
        # PyYAML, and this module is loaded at startup by the URL conf.
        from .api.discovery import discover_odata, discover_openapi

        connector = self._api_connector()
        try:
            if connector.is_odata:
                result = discover_odata(connector)
            else:
                result = discover_openapi(connector, url=request.data.get("url") or None, document=self._uploaded_spec())
        except ApiRequestError as exc:
            return Response({"detail": str(exc), "code": "api_request_failed"}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(result, status=status.HTTP_200_OK)

    def _uploaded_spec(self):
        upload = self.request.FILES.get("document")
        if upload is None:
            return None
        limit = limits.MAX_PAGE_BYTES
        content = upload.read(limit + 1)
        if len(content) > limit:
            raise serializers.ValidationError({"document": f"The document is larger than {limit // (1024 * 1024)} MB."})
        return content.decode("utf-8", errors="replace")

    def try_endpoint(self, request, *args, **kwargs):
        """Reads the first records of an endpoint configuration that isn't
        saved — a new one, or an existing one being edited (§6.1)."""
        from .api.discovery import try_endpoint

        connector = self._api_connector()
        data = {"name": "preview", **request.data}
        serializer = ApiEndpointSerializer(data=data, context={**self.get_serializer_context(), "dry_run": True})
        serializer.is_valid(raise_exception=True)
        endpoint = ApiEndpoint(datasource=connector.datasource, **serializer.validated_data)
        try:
            result = try_endpoint(connector, endpoint)
        except ApiRequestError as exc:
            return Response({"ok": False, "message": str(exc)}, status=status.HTTP_200_OK)
        return Response({"ok": True, **result}, status=status.HTTP_200_OK)

    def bulk_create(self, request, *args, **kwargs):
        """All or nothing: one refused proposal and none is created, with the
        refusals listed by position."""
        self._api_connector()
        items = request.data.get("endpoints")
        if not isinstance(items, list) or not items:
            raise serializers.ValidationError({"endpoints": "Send the proposals to create, as a non-empty list."})

        errors, valid, names = {}, [], set()
        for index, item in enumerate(items):
            serializer = ApiEndpointProposalSerializer(data=item, context=self.get_serializer_context())
            if not serializer.is_valid():
                errors[index] = serializer.errors
            elif serializer.validated_data["name"] in names:
                errors[index] = {"name": ["Twice in this list."]}
            else:
                names.add(serializer.validated_data["name"])
                valid.append(serializer)
        if errors:
            raise serializers.ValidationError({"endpoints": errors})

        with transaction.atomic():
            created = [serializer.save() for serializer in valid]
        return Response(ApiEndpointSerializer(created, many=True).data, status=status.HTTP_201_CREATED)


class ApiEndpointViewSet(
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """Retrieve/update/delete one endpoint — mounted at /api-endpoints/{pk}/.
    Deleting an endpoint leaves its catalogued tables alone: removing tables
    from the catalog is the introspection picker's job, behind its own
    confirmation (API_DATASOURCES.md)."""

    serializer_class = ApiEndpointSerializer
    permission_classes = (HasModulePermission(Module.DATASOURCES),)

    def get_endpoint(self):
        if not hasattr(self, "_endpoint"):
            self._endpoint = get_object_or_404(
                ApiEndpoint.objects.select_related("datasource__db_type", "datasource__project"), pk=self.kwargs["pk"]
            )
        return self._endpoint

    def get_project(self):
        return self.get_endpoint().datasource.project

    def get_object(self):
        obj = self.get_endpoint()
        self.check_object_permissions(self.request, obj)
        return obj
