"""Knowledge Graph endpoint (`apps.projects.graph`)."""

from unittest.mock import patch

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable, TableRelation
from apps.datasources.models import DataSource, DBType
from apps.knowledge.models import DocInsight, DsDocument
from apps.kpis.models import KpiDomain, KpiMetricLineage, ProjectKpi
from apps.organizations.models import Organization, OrganizationMembership
from apps.sqldev.models import QueryExec

from .models import Project, UserProjectRole


class ProjectGraphTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Graph Corp", slug="graph-corp")
        self.owner = User.objects.create_user(username="gowner", email="gowner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.viewer = User.objects.create_user(username="gviewer", email="gviewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        self.project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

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
            datasource=self.sales, schema_name="public", table_name="orders", row_count=10
        )
        self.customers = DsTable.objects.create(datasource=self.sales, schema_name="public", table_name="customers")
        self.shipments = DsTable.objects.create(datasource=self.ops, schema_name="public", table_name="shipments")
        self.order_amount = DsColumn.objects.create(ds_table=self.orders, name="amount", data_type="numeric")
        self.order_customer = DsColumn.objects.create(ds_table=self.orders, name="customer_id", data_type="int")
        self.customer_id = DsColumn.objects.create(
            ds_table=self.customers, name="id", data_type="int", is_primary_key=True
        )
        self.shipment_order = DsColumn.objects.create(ds_table=self.shipments, name="order_id", data_type="int")
        self.order_id = DsColumn.objects.create(ds_table=self.orders, name="id", data_type="int")

        self.relation = TableRelation.objects.create(
            from_column=self.order_customer, to_column=self.customer_id, is_validated=True
        )
        # Crosses datasources: dropped when either side is filtered out.
        self.cross_relation = TableRelation.objects.create(from_column=self.shipment_order, to_column=self.order_id)

        domain = KpiDomain.objects.get(code="finance")
        self.kpi = ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Revenue", status=ProjectKpi.Status.VALIDATED,
            created_by=self.owner,
        )
        KpiMetricLineage.objects.create(kpi=self.kpi, ds_column=self.order_amount, role=KpiMetricLineage.Role.NUMERATOR)
        KpiMetricLineage.objects.create(kpi=self.kpi, ds_column=self.order_id, role=KpiMetricLineage.Role.FILTER)
        rejected = ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Rejected KPI", status=ProjectKpi.Status.REJECTED,
            created_by=self.owner,
        )
        KpiMetricLineage.objects.create(kpi=rejected, ds_column=self.order_amount, role=KpiMetricLineage.Role.NUMERATOR)
        archived = ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Archived KPI", status=ProjectKpi.Status.VALIDATED,
            is_archived=True, created_by=self.owner,
        )
        KpiMetricLineage.objects.create(kpi=archived, ds_column=self.order_amount, role=KpiMetricLineage.Role.NUMERATOR)

        self.query = QueryExec.objects.create(
            project=self.project, datasource=self.sales, status=QueryExec.Status.FINAL,
            source_sql="SELECT * FROM public.orders o JOIN customers c ON c.id = o.customer_id",
        )
        QueryExec.objects.create(
            project=self.project, datasource=self.sales, status=QueryExec.Status.DRAFT,
            source_sql="SELECT * FROM orders",
        )
        QueryExec.objects.create(
            project=self.project, datasource=self.sales, status=QueryExec.Status.FINAL, is_archived=True,
            source_sql="SELECT * FROM orders",
        )

        document = DsDocument.objects.create(
            datasource=self.sales, title="Spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT, content_type=DsDocument.ContentType.MARKDOWN,
        )
        self.accepted = DocInsight.objects.create(
            document=document, kind=DocInsight.Kind.BUSINESS_RULE, statement="Orders are never deleted.",
            evidence="e", status=DocInsight.Status.ACCEPTED, ds_table=self.orders,
        )
        # Linked through its column only.
        self.draft = DocInsight.objects.create(
            document=document, kind=DocInsight.Kind.GLOSSARY, statement="Customer id is the CRM key.",
            evidence="e", ds_column=self.customer_id,
        )
        DocInsight.objects.create(
            document=document, kind=DocInsight.Kind.GLOSSARY, statement="rejected", evidence="e",
            status=DocInsight.Status.REJECTED, ds_table=self.orders,
        )
        DocInsight.objects.create(document=document, kind=DocInsight.Kind.OTHER, statement="unlinked", evidence="e")

        self.url = f"/api/v1/projects/{self.project.id}/graph/"

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def node_ids(self, response):
        return {node["id"] for node in response.data["nodes"]}

    def edges_of(self, response, kind):
        return [edge for edge in response.data["edges"] if edge["kind"] == kind]

    def test_returns_every_node_kind(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["truncated"])
        self.assertEqual(
            self.node_ids(response),
            {
                f"datasource:{self.sales.id}",
                f"datasource:{self.ops.id}",
                f"table:{self.orders.id}",
                f"table:{self.customers.id}",
                f"table:{self.shipments.id}",
                f"kpi:{self.kpi.id}",
                f"query:{self.query.id}",
                f"insight:{self.accepted.id}",
                f"insight:{self.draft.id}",
            },
        )

    def test_table_nodes_carry_catalog_facts(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)
        orders = next(n for n in response.data["nodes"] if n["id"] == f"table:{self.orders.id}")
        self.assertEqual(orders["label"], "public.orders")
        self.assertEqual(orders["row_count"], 10)
        self.assertTrue(orders["profiled"])
        self.assertEqual(orders["column_count"], 3)
        self.assertEqual(orders["datasource"], "Sales")
        self.assertIn("documentation_status", orders)
        customers = next(n for n in response.data["nodes"] if n["id"] == f"table:{self.customers.id}")
        self.assertFalse(customers["profiled"])
        query = next(n for n in response.data["nodes"] if n["kind"] == "query")
        self.assertEqual(query["label"], f"Query {self.query.table_seq}")

    def test_edges_of_every_kind(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)

        contains = {(e["source"], e["target"]) for e in self.edges_of(response, "contains")}
        self.assertIn((f"datasource:{self.sales.id}", f"table:{self.orders.id}"), contains)
        self.assertIn((f"datasource:{self.ops.id}", f"table:{self.shipments.id}"), contains)
        self.assertEqual(len(contains), 3)

        relations = {e["relation_id"]: e for e in self.edges_of(response, "relation")}
        self.assertEqual(set(relations), {self.relation.id, self.cross_relation.id})
        relation = relations[self.relation.id]
        self.assertEqual(
            (relation["source"], relation["target"]), (f"table:{self.orders.id}", f"table:{self.customers.id}")
        )
        self.assertTrue(relation["validated"])
        self.assertEqual((relation["from_column"], relation["to_column"]), ("customer_id", "id"))
        self.assertFalse(relations[self.cross_relation.id]["validated"])

        measures = self.edges_of(response, "measures")
        self.assertEqual(len(measures), 1)  # one edge per (KPI, table)
        self.assertEqual(measures[0]["target"], f"table:{self.orders.id}")
        self.assertEqual(sorted(measures[0]["columns"]), ["amount", "id"])
        self.assertEqual(sorted(measures[0]["roles"]), ["filter", "numerator"])

        reads = {e["target"] for e in self.edges_of(response, "reads")}
        self.assertEqual(reads, {f"table:{self.orders.id}", f"table:{self.customers.id}"})

        describes = {(e["source"], e["target"]) for e in self.edges_of(response, "describes")}
        self.assertEqual(
            describes,
            {
                (f"insight:{self.accepted.id}", f"table:{self.orders.id}"),
                (f"insight:{self.draft.id}", f"table:{self.customers.id}"),
            },
        )

    def test_every_edge_joins_two_returned_nodes(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)
        ids = self.node_ids(response)
        for edge in response.data["edges"]:
            self.assertIn(edge["source"], ids)
            self.assertIn(edge["target"], ids)

    def test_datasource_filter(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"datasource": self.ops.id})
        self.assertEqual(
            self.node_ids(response), {f"datasource:{self.ops.id}", f"table:{self.shipments.id}"}
        )
        # The cross-datasource relation lost its other end.
        self.assertEqual(self.edges_of(response, "relation"), [])

        response = self.client.get(f"{self.url}?datasource={self.ops.id}&datasource={self.sales.id}")
        self.assertEqual(len(self.edges_of(response, "relation")), 2)

    def test_kinds_filter(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"kinds": "table,kpi"})
        self.assertEqual({n["kind"] for n in response.data["nodes"]}, {"table", "kpi"})
        self.assertEqual({e["kind"] for e in response.data["edges"]}, {"relation", "measures"})

        # Unknown kinds are ignored; nothing valid left means every kind.
        response = self.client.get(self.url, {"kinds": "bogus"})
        self.assertEqual(len(response.data["nodes"]), 9)

    def test_truncates_past_the_cap(self):
        self.auth_as(self.owner)
        with patch("apps.projects.graph.GRAPH_NODE_CAP", 4):
            response = self.client.get(self.url)
        self.assertTrue(response.data["truncated"])
        self.assertEqual(len(response.data["nodes"]), 4)
        # Backbone first: both datasources, then the first tables.
        self.assertEqual([n["kind"] for n in response.data["nodes"]], ["datasource", "datasource", "table", "table"])
        ids = self.node_ids(response)
        for edge in response.data["edges"]:
            self.assertIn(edge["source"], ids)
            self.assertIn(edge["target"], ids)

    def test_viewer_can_read(self):
        self.auth_as(self.viewer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_non_member_gets_404(self):
        outsider = User.objects.create_user(username="goutsider", email="go@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_anonymous_is_refused(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_read_only(self):
        self.auth_as(self.owner)
        response = self.client.post(self.url, {})
        self.assertIn(
            response.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_405_METHOD_NOT_ALLOWED)
        )
