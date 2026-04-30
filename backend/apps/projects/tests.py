from django.contrib.auth.models import User
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable, TableRelation
from apps.datasources.models import DataSource, DBType
from apps.knowledge.models import DocInsight, DsDocument
from apps.kpis.models import KpiDomain, KpiMetricLineage, ProjectKpi
from apps.llm.models import LLMCallLog
from apps.organizations.models import Organization, OrganizationMembership
from apps.sqldev.models import QueryExec

from .models import Project, ProjectUiOrder, UserProjectRole


class ProjectTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.outsider = User.objects.create_user(
            username="outsider", email="outsider@example.com", password="pw123456789"
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_create_project_makes_creator_project_owner(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/organizations/{self.org.slug}/projects/",
            {"name": "Warehouse", "description": ""},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["my_roles"], ["owner"])

        project = Project.objects.get(name="Warehouse")
        self.assertEqual(project.owner, self.owner)
        self.assertTrue(
            UserProjectRole.objects.filter(user=self.owner, project=project, role="owner").exists()
        )

    def test_outsider_cannot_list_or_create_projects_in_org(self):
        self.auth_as(self.outsider)
        response = self.client.get(f"/api/v1/organizations/{self.org.slug}/projects/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        response = self.client.post(
            f"/api/v1/organizations/{self.org.slug}/projects/", {"name": "X"}
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_org_member_can_view_but_not_edit_project(self):
        project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=project, role=UserProjectRole.Role.OWNER)
        member = User.objects.create_user(username="member", email="member@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=member, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )

        self.auth_as(member)
        response = self.client.get(f"/api/v1/projects/{project.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.patch(f"/api/v1/projects/{project.id}/", {"status": "active"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_project_owner_can_update_project(self):
        project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=project, role=UserProjectRole.Role.OWNER)

        self.auth_as(self.owner)
        response = self.client.patch(f"/api/v1/projects/{project.id}/", {"status": "active"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "active")


class ProjectMemberTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

        self.org_member = User.objects.create_user(
            username="orgmember", email="orgmember@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.org_member, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_owner_can_assign_role_to_org_member(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": "orgmember@example.com", "role": "architect"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            UserProjectRole.objects.filter(user=self.org_member, project=self.project, role="architect").exists()
        )

    def test_cannot_assign_role_to_non_org_member(self):
        outsider = User.objects.create_user(
            username="outsider", email="outsider@example.com", password="pw123456789"
        )
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": "outsider@example.com", "role": "viewer"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_remove_last_project_owner(self):
        owner_role = UserProjectRole.objects.get(user=self.owner, project=self.project, role="owner")
        self.auth_as(self.owner)
        response = self.client.delete(f"/api/v1/projects/{self.project.id}/members/{owner_role.id}/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ProjectDashboardTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER)

        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        pg_type = DBType.objects.get(code="postgresql")
        self.ds1 = DataSource.objects.create(
            project=self.project, db_type=pg_type, name="ds1", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        self.ds2 = DataSource.objects.create(
            project=self.project, db_type=pg_type, name="ds2", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )

        table1 = DsTable.objects.create(datasource=self.ds1, schema_name="public", table_name="orders")
        table2 = DsTable.objects.create(datasource=self.ds1, schema_name="public", table_name="unused")
        DsTable.objects.create(datasource=self.ds2, schema_name="public", table_name="extra")
        col_a = DsColumn.objects.create(ds_table=table1, name="amount", data_type="numeric")
        col_b = DsColumn.objects.create(ds_table=table2, name="uncovered_col", data_type="numeric")

        # Profiling: only table1 has been profiled.
        table1.profiling_data = {"row_count": 10}
        table1.save()

        # Relationships: one validated, one pending review.
        col_c = DsColumn.objects.create(ds_table=table2, name="order_id", data_type="int")
        TableRelation.objects.create(from_column=col_a, to_column=col_b, is_validated=True)
        TableRelation.objects.create(from_column=col_c, to_column=col_a)

        # Client documentation: two insights in play, one rejected (excluded).
        document = DsDocument.objects.create(
            datasource=self.ds1, title="Spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT, content_type=DsDocument.ContentType.MARKDOWN,
        )
        DocInsight.objects.create(document=document, kind=DocInsight.Kind.BUSINESS_RULE, statement="a", evidence="a")
        DocInsight.objects.create(
            document=document, kind=DocInsight.Kind.GLOSSARY, statement="b", evidence="b",
            status=DocInsight.Status.ACCEPTED,
        )
        DocInsight.objects.create(
            document=document, kind=DocInsight.Kind.GLOSSARY, statement="c", evidence="c",
            status=DocInsight.Status.REJECTED,
        )

        domain = KpiDomain.objects.get(code="finance")
        kpi_uncovered = ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Revenue", status=ProjectKpi.Status.VALIDATED,
            created_by=self.owner,
        )
        KpiMetricLineage.objects.create(kpi=kpi_uncovered, ds_column=col_b, role=KpiMetricLineage.Role.NUMERATOR)
        archived_kpi = ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Archived KPI", status=ProjectKpi.Status.VALIDATED,
            is_archived=True, created_by=self.owner,
        )
        ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Draft KPI", status=ProjectKpi.Status.DRAFT,
            created_by=self.owner,
        )

        QueryExec.objects.create(project=self.project, datasource=self.ds1, status=QueryExec.Status.FINAL, created_by=self.owner)
        QueryExec.objects.create(project=self.project, datasource=self.ds1, status=QueryExec.Status.FINAL, created_by=self.owner)
        QueryExec.objects.create(project=self.project, datasource=self.ds1, status=QueryExec.Status.DRAFT, created_by=self.owner)
        QueryExec.objects.create(
            project=self.project, datasource=self.ds1, status=QueryExec.Status.FINAL, is_archived=True, created_by=self.owner
        )

        LLMCallLog.objects.create(
            project=self.project, task_name="t1", provider="claude", prompt="p", status="success",
            prompt_tokens=100, completion_tokens=50,
        )
        LLMCallLog.objects.create(
            project=self.project, task_name="t2", provider="claude", prompt="p", status="failure",
        )
        LLMCallLog.objects.create(
            project=self.project, task_name="t3", provider="claude", prompt="p", status="success",
            prompt_tokens=200,
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_dashboard_counts(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {
                "datasource_count": 2,
                "source_table_count": 3,
                "profiled_table_count": 1,
                "relation_count": 2,
                "insight_count": 2,
                "approved_kpi_count": 1,
                "final_query_count": 2,
                "total_tokens": 350,
            },
        )

    def test_any_project_member_can_view_dashboard(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_outsider_gets_404(self):
        outsider = User.objects.create_user(username="outsider", email="outsider@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def breakdown(self, tile, **params):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/breakdown/{tile}/", params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data["items"]

    def test_breakdown_datasources_is_table_count_per_datasource(self):
        self.assertEqual(self.breakdown("datasources"), [{"label": "ds1", "value": 2}, {"label": "ds2", "value": 1}])

    def test_breakdown_source_tables_is_full_documentation_status_range(self):
        # All 3 fixture tables have no grain/ai_description/table_role/business
        # key/relations, so compute_readiness leaves every one NOT_STARTED —
        # this also exercises the zero-fill for draft/ready.
        self.assertEqual(
            self.breakdown("source_tables"),
            [{"label": "Not started", "value": 3}, {"label": "Draft", "value": 0}, {"label": "Ready", "value": 0}],
        )

    def test_breakdown_profiled_tables_per_datasource(self):
        self.assertEqual(
            self.breakdown("profiled_tables"), [{"label": "ds1", "value": 1}, {"label": "ds2", "value": 0}]
        )

    def test_breakdown_relations_by_review_state(self):
        self.assertEqual(
            self.breakdown("relations"),
            [{"label": "Validated", "value": 1}, {"label": "Pending review", "value": 1}],
        )

    def test_breakdown_insights_by_kind_excludes_rejected(self):
        items = {item["label"]: item["value"] for item in self.breakdown("insights")}
        self.assertEqual(items["Glossary term"], 1)
        self.assertEqual(items["Business rule"], 1)
        self.assertEqual(sum(items.values()), 2)

    def test_breakdown_approved_kpis_by_domain(self):
        self.assertEqual(self.breakdown("approved_kpis"), [{"label": "Finance", "value": 1}])

    def test_breakdown_final_queries_is_full_status_funnel_excluding_archived(self):
        self.assertEqual(
            self.breakdown("final_queries"),
            [
                {"label": "Draft", "value": 1},
                {"label": "Generated", "value": 0},
                {"label": "Final", "value": 2},
                {"label": "Failed", "value": 0},
            ],
        )

    def test_breakdown_tokens_by_task_defaults_and_sums_prompt_plus_completion(self):
        self.assertEqual(
            self.breakdown("tokens"),
            [{"label": "t3", "value": 200}, {"label": "t1", "value": 150}, {"label": "t2", "value": 0}],
        )

    def test_breakdown_tokens_by_provider(self):
        self.assertEqual(
            self.breakdown("tokens", dimension="provider"),
            [
                {"label": "Claude (Anthropic)", "value": 350},
                {"label": "ChatGPT (OpenAI)", "value": 0},
                {"label": "Azure OpenAI", "value": 0},
            ],
        )

    def test_breakdown_tokens_by_status(self):
        self.assertEqual(
            self.breakdown("tokens", dimension="status"),
            [{"label": "Success", "value": 350}, {"label": "Failure", "value": 0}],
        )

    def test_breakdown_tokens_by_user_labels_null_triggered_by_as_system(self):
        self.assertEqual(self.breakdown("tokens", dimension="user"), [{"label": "System", "value": 350}])

    def test_breakdown_tokens_rejects_unknown_dimension(self):
        self.auth_as(self.owner)
        response = self.client.get(
            f"/api/v1/projects/{self.project.id}/dashboard/breakdown/tokens/", {"dimension": "bogus"}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_removed_warehouse_tiles_are_unknown(self):
        self.auth_as(self.owner)
        for tile in ("used_source_tables", "approved_star_tables", "uncovered_kpis"):
            response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/breakdown/{tile}/")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, tile)

    def test_breakdown_unknown_tile_is_400(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/breakdown/bogus_tile/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_breakdown_any_project_member_can_read(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/breakdown/approved_kpis/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_breakdown_outsider_gets_404(self):
        outsider = User.objects.create_user(username="outsider2", email="outsider2@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/dashboard/breakdown/approved_kpis/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


    def test_lineage_lists_kpi_columns_and_final_query_tables(self):
        # Two queries on ds1 read real tables; the archived and draft ones are left out.
        QueryExec.objects.filter(project=self.project, status=QueryExec.Status.FINAL, is_archived=False).update(
            source_sql="SELECT * FROM public.orders o JOIN nowhere n ON 1=1"
        )
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Revenue (validated) and Draft KPI are kept; only Revenue has lineage.
        self.assertEqual([kpi["name"] for kpi in response.data["kpis"]], ["Revenue"])
        self.assertEqual(response.data["kpis"][0]["columns"][0]["column"], "uncovered_col")
        self.assertEqual(response.data["kpis"][0]["columns"][0]["datasource"], "ds1")

        self.assertEqual(len(response.data["queries"]), 2)
        first = response.data["queries"][0]
        self.assertEqual([t["table"] for t in first["tables"]], ["public.orders"])
        self.assertEqual(first["unresolved"], ["nowhere"])
        self.assertEqual(first["name"], "Query 1")

    def test_lineage_outsider_gets_404(self):
        outsider = User.objects.create_user(username="loutsider", email="lo@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

class ProjectUiOrderTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_get_with_no_saved_row_returns_empty_order(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"scope": "kpi_domains", "order": []})

    def test_put_then_get_round_trips(self):
        self.auth_as(self.owner)
        response = self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/",
            {"order": ["sales", "finance", "ops"]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["order"], ["sales", "finance", "ops"])

        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.data["order"], ["sales", "finance", "ops"])

    def test_viewer_can_read_and_write_their_own_order(self):
        self.auth_as(self.viewer)
        response = self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/", {"order": ["finance"]}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.data["order"], ["finance"])

    def test_two_users_have_independent_orders_for_the_same_scope(self):
        self.auth_as(self.owner)
        self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/", {"order": ["finance", "sales"]}, format="json"
        )
        self.auth_as(self.viewer)
        self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/", {"order": ["sales", "finance"]}, format="json"
        )

        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.data["order"], ["finance", "sales"])

        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.data["order"], ["sales", "finance"])

    def test_put_with_duplicate_ids_returns_400(self):
        self.auth_as(self.owner)
        response = self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/",
            {"order": ["finance", "finance"]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_org_member_gets_404(self):
        outsider = User.objects.create_user(username="outsider", email="outsider@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_saving_one_scope_does_not_affect_another_scope(self):
        self.auth_as(self.owner)
        self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/", {"order": ["finance"]}, format="json"
        )
        self.client.put(
            f"/api/v1/projects/{self.project.id}/ui-order/kpi_lines:1/", {"order": ["7", "3"]}, format="json"
        )

        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_domains/")
        self.assertEqual(response.data["order"], ["finance"])
        response = self.client.get(f"/api/v1/projects/{self.project.id}/ui-order/kpi_lines:1/")
        self.assertEqual(response.data["order"], ["7", "3"])
        self.assertEqual(ProjectUiOrder.objects.filter(user=self.owner, project=self.project).count(), 2)


class SourceIQScopeTests(SimpleTestCase):
    """SourceIQ analyses sources; it doesn't build or deploy anything. These
    guards pin the product's scope: the installed apps and the permission
    modules are exactly SourceIQ's, every `apps.*` import resolves to an
    installed app, and a project is only a container of sources."""

    SOURCEIQ_APPS = {
        "accounts", "audit", "authz", "organizations", "projects", "datasources",
        "catalog", "knowledge", "llm", "kpis", "sqldev", "agents_studio",
        "agents_workspace", "agents_runtime", "agents_realtime", "documentation",
        "origin_systems",
    }
    SOURCEIQ_MODULES = {
        "dashboard", "datasources", "catalog", "kpis", "sqldev", "documentation",
        "agents_studio", "agents_workspace", "project_settings", "org_settings",
        "org_members", "org_projects", "org_billing", "org_audit",
    }

    def test_installed_apps_are_exactly_sourceiq_apps(self):
        from django.conf import settings

        local = {name.split(".", 1)[1] for name in settings.INSTALLED_APPS if name.startswith("apps.")}
        self.assertEqual(local, self.SOURCEIQ_APPS)

    def test_every_app_import_resolves_to_an_installed_app(self):
        import re
        from pathlib import Path

        apps_dir = Path(__file__).resolve().parent.parent
        pattern = re.compile(r"^\s*(?:from|import)\s+apps\.(\w+)", re.MULTILINE)
        offenders = sorted(
            f"{path.relative_to(apps_dir)}: apps.{name}"
            for path in apps_dir.rglob("*.py")
            for name in pattern.findall(path.read_text(encoding="utf-8"))
            if name not in self.SOURCEIQ_APPS
        )
        self.assertEqual(offenders, [])

    def test_permission_modules_are_exactly_sourceiq_modules(self):
        from apps.authz.enums import Module

        self.assertEqual(set(Module.values), self.SOURCEIQ_MODULES)

    def test_a_project_needs_no_target_platform(self):
        self.assertNotIn("tech", {field.name for field in Project._meta.get_fields()})
