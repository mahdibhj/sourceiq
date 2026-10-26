"""Column-level lineage (`column_lineage.py`, SQL_DEV.md §7): sqlglot over the
stored SQL, resolved against the catalog, never guessing."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn
from apps.datasources.connectors import PostgresConnector
from apps.datasources.models import DataSource, DBType
from apps.organizations.models import OrganizationMembership
from apps.projects.models import UserProjectRole

from .column_lineage import column_lineage
from .models import QueryExec, SourceRoutine
from .routines import scan_datasource_routines
from .tests import make_datasource, make_project, make_table


def add_columns(table, *names):
    for name in names:
        DsColumn.objects.create(ds_table=table, name=name, data_type="text")
    return table


def sources(result, output):
    item = next(c for c in result["columns"] if c["output"] == output)
    return [(s["status"], s["table"], s["column"]) for s in item["sources"]]


def outputs(result):
    return [c["output"] for c in result["columns"]]


class ColumnLineageTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("collin")
        self.ds = make_datasource(self.project, self.owner)
        self.orders = add_columns(make_table(self.ds, "orders", "sales"), "amount", "customer_id")
        self.customers = add_columns(make_table(self.ds, "customers", "sales"), "name")
        add_columns(make_table(self.ds, "orders", "archive"), "amount")  # makes bare `orders` ambiguous

    def lineage(self, sql, dialect="postgresql", datasource=None):
        return column_lineage(sql, datasource or self.ds, dialect_code=dialect)

    def test_aliases_and_joins(self):
        result = self.lineage(
            "SELECT o.amount AS total, c.name FROM sales.orders o JOIN sales.customers c ON c.id = o.customer_id"
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(outputs(result), ["total", "name"])
        self.assertEqual(sources(result, "total"), [("resolved", "sales.orders", "amount")])
        self.assertEqual(sources(result, "name"), [("resolved", "sales.customers", "name")])
        item = result["columns"][0]
        self.assertEqual(item["transformation"], "direct")
        amount = self.orders.columns.get(name="amount")
        self.assertEqual((item["sources"][0]["table_id"], item["sources"][0]["column_id"]), (self.orders.id, amount.id))

    def test_star_is_expanded_against_the_catalog(self):
        result = self.lineage("SELECT * FROM sales.customers")
        self.assertEqual(outputs(result), ["id", "name"])
        self.assertEqual(sources(result, "name"), [("resolved", "sales.customers", "name")])

    def test_ctes_are_traced_through(self):
        result = self.lineage(
            "WITH big AS (SELECT o.id, o.amount * 2 AS doubled FROM sales.orders o) "
            "SELECT b.doubled, b.id FROM big b"
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(sources(result, "doubled"), [("resolved", "sales.orders", "amount")])
        doubled = result["columns"][0]
        self.assertEqual(doubled["transformation"], "derived")
        self.assertEqual(result["columns"][1]["transformation"], "direct")

    def test_subqueries_and_aggregates(self):
        result = self.lineage(
            "SELECT x.customer_id, x.spent, "
            "(SELECT max(c.name) FROM sales.customers c WHERE c.id = x.customer_id) AS cname "
            "FROM (SELECT customer_id, sum(amount) AS spent FROM sales.orders GROUP BY customer_id) x"
        )
        self.assertEqual(sources(result, "spent"), [("resolved", "sales.orders", "amount")])
        self.assertEqual(sources(result, "cname"), [("resolved", "sales.customers", "name")])

    def test_unions_merge_both_branches(self):
        result = self.lineage("SELECT o.amount FROM sales.orders o UNION ALL SELECT a.amount FROM archive.orders a")
        self.assertEqual(
            sorted(sources(result, "amount")),
            [("resolved", "archive.orders", "amount"), ("resolved", "sales.orders", "amount")],
        )

    def test_ambiguous_table_is_never_guessed(self):
        result = self.lineage("SELECT o.amount FROM orders o")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(sources(result, "amount"), [("ambiguous", None, None)])

    def test_star_over_an_ambiguous_or_unknown_table_is_reported_not_expanded(self):
        result = self.lineage("SELECT * FROM orders")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(outputs(result), ["*"])
        self.assertTrue(result["warnings"])

    def test_ambiguous_unqualified_column_is_never_guessed(self):
        result = self.lineage("SELECT id FROM sales.orders o JOIN sales.customers c ON c.id = o.customer_id")
        self.assertEqual(sources(result, "id"), [("ambiguous", None, None)])

    def test_unknown_table_and_unknown_column_are_unresolved(self):
        result = self.lineage("SELECT m.x, o.nope FROM sales.orders o JOIN mystery m ON 1 = 1")
        self.assertEqual(sources(result, "x"), [("unresolved", None, None)])
        self.assertEqual(sources(result, "nope"), [("unresolved", None, None)])

    def test_constants_and_counts_have_no_source(self):
        result = self.lineage("SELECT count(*) AS n, 1 AS one FROM sales.orders")
        self.assertEqual(result["status"], "ok")
        self.assertEqual([c["sources"] for c in result["columns"]], [[], []])

    def test_parse_failure_is_reported(self):
        result = self.lineage("SELEC amount FROM")
        self.assertEqual(result["status"], "failed")
        self.assertIn("Could not parse", result["error"])
        self.assertEqual(result["columns"], [])

    def test_non_select_and_empty(self):
        self.assertEqual(self.lineage("DELETE FROM sales.orders")["status"], "failed")
        self.assertEqual(self.lineage("SELECT 1; SELECT 2")["status"], "failed")
        self.assertEqual(self.lineage("")["status"], "empty")

    def test_tsql_brackets_and_case_keep_catalog_spelling(self):
        mssql = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="mssql"), name="erp", host="x", port=1433,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        add_columns(make_table(mssql, "Invoices", "dbo"), "Total")
        result = self.lineage("SELECT TOP 5 [i].[Total] AS Amt FROM [dbo].[Invoices] i", "mssql", mssql)
        self.assertEqual(outputs(result), ["Amt"])
        self.assertEqual(sources(result, "Amt"), [("resolved", "dbo.Invoices", "Total")])

    def test_dialect_comes_from_the_connector(self):
        api = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="rest_api"), name="api", created_by=self.owner
        )
        add_columns(make_table(api, "orders", "api"), "total")
        result = column_lineage('SELECT o."total" FROM api.orders o', api)
        self.assertEqual(sources(result, "total"), [("resolved", "api.orders", "total")])

    def test_view_definition(self):
        result = self.lineage("CREATE VIEW sales.v AS SELECT c.name FROM sales.customers c")
        self.assertEqual(sources(result, "name"), [("resolved", "sales.customers", "name")])


class ColumnLineageApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("colapi")
        self.ds = make_datasource(self.project, self.owner)
        self.orders = add_columns(make_table(self.ds, "orders"), "amount")
        self.viewer = User.objects.create_user(username="cviewer", email="cv@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)
        login = self.client.post("/api/v1/auth/login/", {"username": "cviewer", "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_query_exec_lineage_adds_columns_and_keeps_table_keys(self):
        qe = QueryExec.objects.create(
            project=self.project, datasource=self.ds, source_sql="SELECT o.amount AS a FROM orders o JOIN nowhere n ON 1=1"
        )
        response = self.client.get(f"/api/v1/query-execs/{qe.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([t["table_name"] for t in response.data["tables"]], ["orders"])
        self.assertEqual(response.data["unresolved"], ["nowhere"])
        self.assertEqual(response.data["column_lineage"]["status"], "ok")
        self.assertEqual(response.data["columns"][0]["output"], "a")
        self.assertEqual(response.data["columns"][0]["sources"][0]["column"], "amount")

    def test_unparseable_sql_keeps_table_lineage_and_reports_the_failure(self):
        qe = QueryExec.objects.create(project=self.project, datasource=self.ds, source_sql="SELEC x FROM orders")
        response = self.client.get(f"/api/v1/query-execs/{qe.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([t["table_name"] for t in response.data["tables"]], ["orders"])
        self.assertEqual(response.data["column_lineage"]["status"], "failed")
        self.assertEqual(response.data["columns"], [])

    def test_project_lineage_queries_carry_columns(self):
        QueryExec.objects.create(
            project=self.project, datasource=self.ds, source_sql="SELECT amount FROM public.orders",
            status=QueryExec.Status.FINAL,
        )
        response = self.client.get(f"/api/v1/projects/{self.project.id}/lineage/")
        query = response.data["queries"][0]
        self.assertEqual(set(query) >= {"tables", "unresolved", "ambiguous", "columns", "column_lineage"}, True)
        self.assertEqual(query["columns"][0]["sources"][0]["table"], "public.orders")


class ViewColumnLineageTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("viewcol")
        self.ds = make_datasource(self.project, self.owner)
        self.orders = add_columns(make_table(self.ds, "orders"), "amount")

    def scan(self):
        fetched = {
            "routines": [
                {"schema_name": "public", "name": "v", "kind": "view", "signature": "",
                 "definition": "SELECT o.amount FROM public.orders o"},
                {"schema_name": "public", "name": "p", "kind": "procedure", "signature": "",
                 "definition": "BEGIN INSERT INTO public.orders SELECT 1; END"},
            ],
            "truncated": False,
        }
        with patch.object(PostgresConnector, "list_routines", return_value=fetched):
            scan_datasource_routines(self.ds)

    def test_views_get_column_lineage_procedures_do_not(self):
        self.scan()
        view = SourceRoutine.objects.get(name="v")
        self.assertEqual(view.column_lineage["columns"][0]["sources"][0]["table"], "public.orders")
        self.assertEqual(SourceRoutine.objects.get(name="p").column_lineage, {})

    def test_served_lineage_follows_the_catalog(self):
        from .routines import datasource_routines

        self.scan()
        served = {r["name"]: r for r in datasource_routines(self.ds)}
        source = served["v"]["column_lineage"]["columns"][0]["sources"][0]
        self.assertEqual(source["column_id"], self.orders.columns.get(name="amount").id)
        self.assertIsNone(served["p"]["column_lineage"])
        # The column leaves the catalog: the stored link turns unresolved.
        self.orders.columns.filter(name="amount").delete()
        served = {r["name"]: r for r in datasource_routines(self.ds)}
        self.assertEqual(served["v"]["column_lineage"]["columns"][0]["sources"][0]["status"], "unresolved")
