from django.db.models import Count, F, IntegerField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import AuditEvent
from apps.audit.services import record
from apps.authz.enums import Action, Module
from apps.authz.permissions import HasModulePermission, HasOrganizationModulePermission
from apps.catalog.models import DsTable, TableRelation
from apps.datasources.models import DataSource
from apps.knowledge.models import DocInsight
from apps.kpis.models import KpiMetricLineage, ProjectKpi
from apps.llm.models import LLMCallLog, LLMProviderConfig
from apps.organizations.models import Organization, OrganizationMembership
from apps.sqldev.models import QueryExec
from apps.sqldev.sql_lineage import resolve_table_refs

from .models import Project, ProjectUiOrder, UserProjectRole
from .permissions import IsProjectMember, ProjectAccessPermission
from .serializers import (
    ProjectMemberCreateSerializer,
    ProjectMemberRoleUpdateSerializer,
    ProjectMemberSerializer,
    ProjectSerializer,
    ProjectUiOrderSerializer,
)


def _profile_code(assignment):
    return assignment.role_profile.code if assignment.role_profile_id else None


class OrganizationProjectsViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """List/create projects within an organization — mounted at
    /organizations/{org_slug}/projects/."""

    serializer_class = ProjectSerializer
    # Creating a project is now a modelled right (`org_projects: edit`) instead
    # of something every member silently had — see C-7 of
    # ROLES_AND_PERMISSIONS.md. The hand-rolled membership checks below stay:
    # they scope the queryset, which is a different job from authorizing.
    permission_classes = (HasOrganizationModulePermission(Module.ORG_PROJECTS),)

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get_queryset(self):
        organization = self.get_organization()
        if not OrganizationMembership.objects.filter(user=self.request.user, organization=organization).exists():
            raise Http404
        return Project.objects.filter(organization=organization).select_related("owner").order_by("-created_at")

    def perform_create(self, serializer):
        organization = self.get_organization()
        if not OrganizationMembership.objects.filter(user=self.request.user, organization=organization).exists():
            raise Http404
        project = serializer.save(organization=organization, owner=self.request.user)
        UserProjectRole.objects.create(user=self.request.user, project=project, role=UserProjectRole.Role.OWNER)


class ProjectViewSet(mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Retrieve/update a single project by id — mounted at /projects/{pk}/."""

    serializer_class = ProjectSerializer
    # Not `HasModulePermission(PROJECT_SETTINGS)`: see ProjectAccessPermission.
    # `module` is still declared so the completeness check (SECURITY_REVIEW.md C-05) sees a view
    # that was considered rather than forgotten.
    module = Module.PROJECT_SETTINGS
    permission_classes = (ProjectAccessPermission,)

    def get_project(self):
        # Resolved unscoped on purpose: the permission layer is what turns a
        # non-member into a 404 now, and it does so before the handler runs.
        # `get_queryset` below still scopes retrieval, so the two agree.
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["pk"])
        return self._project

    def get_queryset(self):
        member_org_ids = OrganizationMembership.objects.filter(user=self.request.user).values_list(
            "organization_id", flat=True
        )
        return Project.objects.filter(organization_id__in=member_org_ids).select_related("owner")


class ProjectMemberViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Manage UserProjectRole rows for a project — mounted at /projects/{pk}/members/."""

    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def get_queryset(self):
        return (
            UserProjectRole.objects.filter(project=self.get_project())
            .select_related("user")
            .order_by("-role", "user__username")
        )

    def get_serializer_class(self):
        if self.action == "create":
            return ProjectMemberCreateSerializer
        if self.action in ("update", "partial_update"):
            return ProjectMemberRoleUpdateSerializer
        return ProjectMemberSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project()
        return context

    def perform_create(self, serializer):
        assignment = serializer.save(project=self.get_project())
        record(
            AuditEvent.Event.PROJECT_ROLE_GRANTED,
            request=self.request,
            project=self.get_project(),
            target=assignment.user,
            target_label=assignment.user.username,
            metadata={"role": assignment.role, "role_profile": _profile_code(assignment)},
        )

    def perform_update(self, serializer):
        before = serializer.instance.role
        assignment = serializer.save()
        record(
            AuditEvent.Event.PROJECT_ROLE_GRANTED,
            request=self.request,
            project=assignment.project,
            target=assignment.user,
            target_label=assignment.user.username,
            metadata={
                "role_before": before,
                "role": assignment.role,
                "role_profile": _profile_code(assignment),
            },
        )

    def perform_destroy(self, instance):
        if instance.role == UserProjectRole.Role.OWNER:
            remaining_owners = (
                UserProjectRole.objects.filter(project=instance.project, role=UserProjectRole.Role.OWNER)
                .exclude(pk=instance.pk)
                .count()
            )
            if remaining_owners == 0:
                raise ValidationError("Cannot remove the last owner of a project.")
        project, user, role = instance.project, instance.user, instance.role
        profile_code = _profile_code(instance)
        instance.delete()
        record(
            AuditEvent.Event.PROJECT_ROLE_REVOKED,
            request=self.request,
            project=project,
            target=user,
            target_label=user.username,
            metadata={"role": role, "role_profile": profile_code},
        )


def _project_relations(project):
    """Detected/declared relations whose source column sits in `project`."""
    return TableRelation.objects.filter(from_column__ds_table__datasource__project=project)


def _project_insights(project):
    """Client-documentation insights still in play (rejected ones excluded)."""
    return DocInsight.objects.filter(document__datasource__project=project).exclude(
        status=DocInsight.Status.REJECTED
    )


class ProjectDashboardView(APIView):
    """Overview stat tiles for a project (the root project page) — one number
    per step of the Connect → Discover → Profile → Analyze → Explore →
    Document journey, each a plain DB COUNT/SUM pushed to the database, same
    style as the per-datasource Catalog dashboard (`DataSourceDashboardView`
    in `apps.catalog.views`).

    Deliberately reads across downstream apps (datasources, catalog,
    knowledge, kpis, sqldev, llm) — `projects` is the one app every other app
    already depends on, so a read-only aggregator living here is a leaf
    exception to that layering, not a new dependency edge (none of them
    import back from here)."""

    permission_classes = (HasModulePermission(Module.DASHBOARD),)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["pk"])
        return self._project

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        tables = DsTable.objects.filter(datasource__project=project)

        token_totals = LLMCallLog.objects.filter(project=project).aggregate(
            prompt=Sum("prompt_tokens"), completion=Sum("completion_tokens")
        )
        total_tokens = (token_totals["prompt"] or 0) + (token_totals["completion"] or 0)

        return Response(
            {
                "datasource_count": DataSource.objects.filter(project=project).count(),
                "source_table_count": tables.count(),
                "profiled_table_count": tables.filter(profiling_data__isnull=False).count(),
                "relation_count": _project_relations(project).count(),
                "insight_count": _project_insights(project).count(),
                "approved_kpi_count": ProjectKpi.objects.filter(
                    project=project, status=ProjectKpi.Status.VALIDATED, is_archived=False
                ).count(),
                "final_query_count": QueryExec.objects.filter(
                    project=project, status=QueryExec.Status.FINAL, is_archived=False
                ).count(),
                "total_tokens": total_tokens,
            }
        )


def _choice_breakdown(queryset, field, choices):
    """Groups `queryset` by `field` (a CharField using `choices`, a
    TextChoices class) and returns one {label, value} entry per *defined*
    choice, in the choices' own declared order, zero-filled for any choice
    with no matching rows. This keeps the bar set fixed and consistently
    ordered run to run — e.g. the full draft/generated/final/failed
    status funnel always renders all 4 bars, not just whichever are
    currently present — rather than a bar chart whose categories silently
    shift as data changes."""
    counts = {row[field]: row["value"] for row in queryset.values(field).annotate(value=Count("id"))}
    return [{"label": label, "value": counts.get(code, 0)} for code, label in choices]


def _free_text_breakdown(queryset, field, empty_label=None):
    """Groups `queryset` by a free-text (or nullable FK) `field` with no
    fixed vocabulary (datasource name, KPI domain, LLM task_name, username)
    — only groups that actually have rows are returned, sorted by count
    descending. A null/blank group is labeled `empty_label` if given,
    otherwise dropped."""
    rows = queryset.values(field).annotate(value=Count("id")).order_by("-value")
    result = []
    for row in rows:
        label = row[field] or empty_label
        if label is None:
            continue
        result.append({"label": label, "value": row["value"]})
    return result


class ProjectDashboardBreakdownView(APIView):
    """Per-tile breakdown charts for the Dashboard's stat tiles (see
    docs/frontend/FRONTEND_SCREENS.md §3.3 for the full per-tile breakdown table)
    — a {label, value}-pair bar-chart payload, computed on demand when a tile
    is clicked rather than bundled into ProjectDashboardView's response
    (which stays a handful of cheap plain counts, fetched unconditionally on
    every dashboard load). All-time totals over the same scope as the tiles
    themselves — no date filtering."""

    permission_classes = (HasModulePermission(Module.DASHBOARD),)

    TOKEN_DIMENSIONS = ("task", "provider", "user", "status")

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["pk"])
        return self._project

    def get(self, request, *args, **kwargs):
        project = self.get_project()
        tile = kwargs["tile"]
        handler = getattr(self, f"_breakdown_{tile}", None)
        if handler is None:
            raise ValidationError({"tile": f"Unknown tile '{tile}'."})
        return Response({"tile": tile, "items": handler(project, request)})

    def _breakdown_datasources(self, project, request):
        rows = (
            DataSource.objects.filter(project=project)
            .annotate(value=Count("tables"))
            .values("name", "value")
            .order_by("-value", "name")
        )
        return [{"label": row["name"], "value": row["value"]} for row in rows]

    def _breakdown_source_tables(self, project, request):
        qs = DsTable.objects.filter(datasource__project=project)
        return _choice_breakdown(qs, "documentation_status", DsTable.DocumentationStatus.choices)

    def _breakdown_profiled_tables(self, project, request):
        rows = (
            DataSource.objects.filter(project=project)
            .annotate(value=Count("tables", filter=Q(tables__profiling_data__isnull=False)))
            .values("name", "value")
            .order_by("-value", "name")
        )
        return [{"label": row["name"], "value": row["value"]} for row in rows]

    def _breakdown_relations(self, project, request):
        qs = _project_relations(project)
        validated = qs.filter(is_validated=True).count()
        return [
            {"label": "Validated", "value": validated},
            {"label": "Pending review", "value": qs.count() - validated},
        ]

    def _breakdown_insights(self, project, request):
        return _choice_breakdown(_project_insights(project), "kind", DocInsight.Kind.choices)

    def _breakdown_approved_kpis(self, project, request):
        qs = ProjectKpi.objects.filter(project=project, status=ProjectKpi.Status.VALIDATED, is_archived=False)
        return _free_text_breakdown(qs, "domain__name")

    def _breakdown_final_queries(self, project, request):
        # Deliberately the full status funnel (draft/generated/final/failed)
        # across all non-archived query execs, not just the final set the tile
        # itself counts — a wider picture of where worksheets sit.
        qs = QueryExec.objects.filter(project=project, is_archived=False)
        return _choice_breakdown(qs, "status", QueryExec.Status.choices)

    def _breakdown_tokens(self, project, request):
        dimension = request.query_params.get("dimension", "task")
        if dimension not in self.TOKEN_DIMENSIONS:
            raise ValidationError({"dimension": f"Must be one of {self.TOKEN_DIMENSIONS}."})

        zero = Value(0, output_field=IntegerField())
        qs = LLMCallLog.objects.filter(project=project).annotate(
            tokens=Coalesce(F("prompt_tokens"), zero) + Coalesce(F("completion_tokens"), zero)
        )

        if dimension == "task":
            rows = qs.values("task_name").annotate(value=Sum("tokens")).order_by("-value")
            return [{"label": row["task_name"], "value": row["value"] or 0} for row in rows]
        if dimension == "provider":
            counts = {row["provider"]: row["value"] for row in qs.values("provider").annotate(value=Sum("tokens"))}
            return [
                {"label": label, "value": counts.get(code, 0)} for code, label in LLMProviderConfig.Provider.choices
            ]
        if dimension == "status":
            counts = {row["status"]: row["value"] for row in qs.values("status").annotate(value=Sum("tokens"))}
            return [{"label": label, "value": counts.get(code, 0)} for code, label in LLMCallLog.Status.choices]
        # dimension == "user" — triggered_by is nullable (system-triggered calls).
        rows = qs.values("triggered_by__username").annotate(value=Sum("tokens")).order_by("-value")
        return [
            {"label": row["triggered_by__username"] or "System", "value": row["value"] or 0} for row in rows
        ]


class ProjectUiOrderView(APIView):
    """Generic per-(user, project) drag-reorder store, keyed by an opaque
    `scope` path segment chosen by the frontend feature (e.g. "kpi_domains",
    "kpi_lines:<domain_id>") — see ProjectUiOrder. Any project member may
    read/write their own row (IsProjectMember, not the module grid): this is a
    personal display preference, not project content.

    Kept on `IsProjectMember` rather than moved to `HasModulePermission`: the
    row written is always scoped to `request.user` in the handler, so the
    loosest possible gate is the correct one here, and expressing it as
    `dashboard: edit` would have *narrowed* it to managers for no security
    gain. `module` is declared anyway so the completeness check (SECURITY_REVIEW.md C-05) can
    see this view has been considered rather than forgotten."""

    module = Module.DASHBOARD
    permission_classes = (IsProjectMember,)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def get(self, request, *args, **kwargs):
        scope = kwargs["scope"]
        row = ProjectUiOrder.objects.filter(user=request.user, project=self.get_project(), scope=scope).first()
        return Response({"scope": scope, "order": row.order if row else []})

    def put(self, request, *args, **kwargs):
        scope = kwargs["scope"]
        serializer = ProjectUiOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row, _ = ProjectUiOrder.objects.update_or_create(
            user=request.user,
            project=self.get_project(),
            scope=scope,
            defaults={"order": serializer.validated_data["order"]},
        )
        return Response({"scope": scope, "order": row.order})


class ProjectLineageView(APIView):
    """Data Lineage for a project: which source columns each KPI is computed
    from (`KpiMetricLineage`), and which source tables each finalised SQL
    query reads (`apps.sqldev.sql_lineage`, resolved against the catalog).

    Read-only and catalog-only: the SQL is parsed, never executed. Rejected
    and archived KPIs and non-final or archived queries are left out — lineage
    of work nobody stands behind would be noise."""

    permission_classes = (HasModulePermission(Module.CATALOG),)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["pk"])
        return self._project

    def get(self, request, *args, **kwargs):
        project = self.get_project()

        kpis = {}
        lineage = (
            KpiMetricLineage.objects.filter(kpi__project=project, kpi__is_archived=False)
            .exclude(kpi__status=ProjectKpi.Status.REJECTED)
            .select_related("kpi", "ds_column__ds_table__datasource")
            .order_by("kpi__name", "kpi_id", "id")
        )
        for row in lineage:
            table = row.ds_column.ds_table
            entry = kpis.setdefault(
                row.kpi_id,
                {"id": row.kpi_id, "name": row.kpi.name, "status": row.kpi.status, "columns": []},
            )
            entry["columns"].append(
                {
                    "column_id": row.ds_column_id,
                    "column": row.ds_column.name,
                    "table_id": table.id,
                    "table": f"{table.schema_name}.{table.table_name}",
                    "datasource_id": table.datasource_id,
                    "datasource": table.datasource.name,
                    "role": row.role,
                    "aggregation": row.aggregation,
                }
            )

        # Column-level lineage (SQL_DEV.md §7): sqlglot over the same stored
        # SQL, one catalog read per datasource. Table-level keys are unchanged.
        from apps.datasources.connectors import get_connector
        from apps.sqldev.column_lineage import ColumnCatalog, column_lineage, lineage_keys
        from apps.sqldev.models import SourceRoutine
        from apps.sqldev.routines import routine_payload, scan_payload
        from apps.sqldev.sql_lineage import catalog_index

        catalogs = {}

        def catalog_for(datasource):
            if datasource.id not in catalogs:
                catalogs[datasource.id] = ColumnCatalog(index=catalog_index(datasource))
            return catalogs[datasource.id]

        queries = []
        finals = (
            QueryExec.objects.filter(project=project, status=QueryExec.Status.FINAL, is_archived=False)
            .select_related("datasource__db_type")
            .order_by("datasource__name", "datasource_id", "table_seq")
        )
        for query in finals:
            refs = resolve_table_refs(query.source_sql, query.datasource)
            columns = column_lineage(
                query.source_sql,
                dialect_code=get_connector(query.datasource).dialect.code,
                catalog=catalog_for(query.datasource),
            )
            queries.append(
                {
                    "id": query.id,
                    "name": f"Query {query.table_seq}",
                    "datasource_id": query.datasource_id,
                    "datasource": query.datasource.name,
                    "tables": [
                        {"id": table.id, "table": f"{table.schema_name}.{table.table_name}", "reference": raw}
                        for raw, table in refs["tables"]
                    ],
                    "unresolved": refs["unresolved"],
                    "ambiguous": refs["ambiguous"],
                    **lineage_keys(columns),
                }
            )

        # Views, procedures and functions read from the sources (SQL_DEV.md
        # §18): stored definitions, analysed statically — the scan is the only
        # step that touches a source, and it is triggered separately.
        routines = []
        routine_scans = []
        for datasource in project.datasources.select_related("db_type").order_by("name", "id"):
            routine_scans.append(scan_payload(datasource))
            stored = list(SourceRoutine.objects.filter(datasource=datasource))
            if not stored:
                continue
            catalog = catalog_for(datasource)
            for routine in stored:
                entry = routine_payload(routine, catalog.index, catalog=catalog)
                entry["datasource"] = datasource.name
                routines.append(entry)

        return Response(
            {
                "kpis": list(kpis.values()),
                "queries": queries,
                "routines": routines,
                "routine_scans": routine_scans,
            }
        )
