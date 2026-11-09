"""Data Profiling overview endpoint (`apps.catalog.profiling_views`)."""

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from apps.datasources.models import DataSource, DBType
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import DsColumn, DsTable


def make_project(prefix):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


class ProjectProfilingApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("prof")
        pg = DBType.objects.get(code="postgresql")
        self.sales = DataSource.objects.create(
            project=self.project, db_type=pg, name="Sales", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        self.ops = DataSource.objects.create(
            project=self.project, db_type=pg, name="Ops", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        self.orders = DsTable.objects.create(
            datasource=self.sales, schema_name="public", table_name="orders", row_count=100
        )
        DsColumn.objects.create(
            ds_table=self.orders, name="id", data_type="int", profiling_stats={"null_count": 0, "distinct_count": 100}
        )
        DsColumn.objects.create(ds_table=self.orders, name="note", data_type="text", profiling_stats={"null_count": 80})
        DsColumn.objects.create(ds_table=self.orders, name="half", data_type="text", profiling_stats={"null_count": 50})
        DsColumn.objects.create(ds_table=self.orders, name="raw", data_type="text")
        self.customers = DsTable.objects.create(datasource=self.sales, schema_name="public", table_name="customers")
        DsColumn.objects.create(ds_table=self.customers, name="id", data_type="int")
        self.shipments = DsTable.objects.create(datasource=self.ops, schema_name="public", table_name="shipments")
        self.url = f"/api/v1/projects/{self.project.id}/profiling/"

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_lists_profiling_per_datasource_and_table(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["table_count"], 3)
        self.assertEqual(response.data["profiled_count"], 1)
        self.assertEqual(response.data["null_heavy_threshold_percent"], 50)
        self.assertEqual([ds["name"] for ds in response.data["datasources"]], ["Ops", "Sales"])

        sales = response.data["datasources"][1]
        self.assertEqual((sales["table_count"], sales["profiled_count"]), (2, 1))
        self.assertEqual(sales["null_heavy_column_count"], 2)
        orders = next(t for t in sales["tables"] if t["id"] == self.orders.id)
        self.assertEqual(orders["row_count"], 100)
        self.assertTrue(orders["profiled"])
        self.assertEqual(orders["column_count"], 4)
        self.assertEqual(orders["profiled_column_count"], 3)
        self.assertEqual(orders["null_heavy_column_count"], 2)  # 80 % and exactly 50 %
        self.assertFalse(orders["is_api_child"])
        customers = next(t for t in sales["tables"] if t["id"] == self.customers.id)
        self.assertFalse(customers["profiled"])
        self.assertEqual((customers["column_count"], customers["null_heavy_column_count"]), (1, 0))

    def test_datasource_filter(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"datasource": self.ops.id})
        self.assertEqual([ds["id"] for ds in response.data["datasources"]], [self.ops.id])
        self.assertEqual(response.data["table_count"], 1)

    def test_viewer_can_read(self):
        viewer = User.objects.create_user(username="profviewer", email="pv@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=viewer, project=self.project, role=UserProjectRole.Role.VIEWER)
        self.auth_as(viewer)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_200_OK)

    def test_non_member_gets_404(self):
        outsider = User.objects.create_user(username="profoutsider", email="po@example.com", password="pw123456789")
        self.auth_as(outsider)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_404_NOT_FOUND)

    def test_anonymous_is_refused(self):
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_401_UNAUTHORIZED)
