"""Views, stored procedures and functions (SQL_DEV.md §18): static analysis
of definitions, the per-dialect catalog queries, the scan, the API, the
project lineage's `routines` section, and a live read on PostgreSQL."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.datasources.connectors import (
    MssqlConnector,
    PostgresConnector,
    SqlConnector,
    get_connector,
    validate_read_only_select,
)
from apps.datasources.models import DataSource, DBType
from apps.organizations.models import OrganizationMembership
from apps.projects.models import UserProjectRole

from .models import QueryExec, RoutineScan, SourceRoutine
from .routine_analysis import analyse_definition, strip_literals_and_comments
from .routines import routine_payload, scan_datasource_routines
from .sql_lineage import catalog_index
from .tests import make_datasource, make_project, make_table

TSQL_PROCEDURE = """
CREATE PROCEDURE dbo.load_sales @d date AS
BEGIN
  -- INSERT INTO commented.out
  /* DELETE FROM also.commented */
  SET NOCOUNT ON;
  DELETE FROM staging.sales WHERE sale_date = @d;
  INSERT INTO staging.sales (id, amount)
  SELECT o.id, o.amount FROM sales.orders o JOIN sales.customers c ON c.id = o.customer_id
  WHERE DATEPART(year, o.created_at) = 2024;
  UPDATE s SET s.flag = 1 FROM staging.sales s JOIN ref.flags f ON f.id = s.id;
  SELECT * INTO #tmp FROM sales.returns;
  INSERT INTO @log (id) SELECT id FROM #tmp;
  SELECT id INTO archive.snapshot FROM sales.orders;
  MERGE INTO dw.fact_sales AS t USING staging.sales AS s ON t.id = s.id
    WHEN MATCHED THEN UPDATE SET t.amount = s.amount
    WHEN NOT MATCHED THEN INSERT (id) VALUES (s.id);
  TRUNCATE TABLE staging.tmp_load;
  EXEC dbo.refresh_stats;
  RAISERROR('DELETE FROM nowhere', 16, 1);
END
"""

PG_FUNCTION = """CREATE OR REPLACE FUNCTION public.refresh(p integer)
 RETURNS void
 LANGUAGE plpgsql
AS $function$
DECLARE v int;
BEGIN
  SELECT count(*) INTO v FROM public.orders WHERE status IS DISTINCT FROM 'x'
    AND EXTRACT(year FROM created_at) = 2024;
  INSERT INTO public.order_stats (n) VALUES (v) ON CONFLICT (id) DO UPDATE SET n = excluded.n;
  DELETE FROM public.old_orders o USING public.orders x WHERE o.id = x.id;
  PERFORM 1 FROM generate_series(1, 3);
  FOR r IN SELECT * FROM public.items FOR UPDATE LOOP END LOOP;
  CALL public.other_proc(1);
  RAISE NOTICE 'select * from fake_table';
END;
$function$
"""


class RoutineAnalysisTests(SimpleTestCase):
    """`routine_analysis.analyse_definition` — reads vs writes, statically."""

    def test_tsql_procedure_reads_and_writes(self):
        result = analyse_definition(TSQL_PROCEDURE, "mssql")
        self.assertEqual(
            result["writes"], ["staging.sales", "dw.fact_sales", "staging.tmp_load", "archive.snapshot"]
        )
        self.assertEqual(
            result["reads"], ["sales.orders", "sales.customers", "staging.sales", "ref.flags", "sales.returns"]
        )
        self.assertEqual(result["calls"], ["dbo.refresh_stats"])

    def test_comments_and_string_literals_are_not_references(self):
        result = analyse_definition(TSQL_PROCEDURE, "mssql")
        everything = result["reads"] + result["writes"]
        for name in ("commented.out", "also.commented", "nowhere"):
            self.assertNotIn(name, everything)

    def test_tsql_temp_tables_and_table_variables_are_left_out(self):
        result = analyse_definition(TSQL_PROCEDURE, "mssql")
        self.assertFalse([r for r in result["reads"] + result["writes"] if r.startswith(("#", "@"))])

    def test_a_cte_declared_with_a_column_list_is_not_a_table_read(self):
        # Regression, found live on AdventureWorks: T-SQL's recursive CTEs
        # name their columns (`WITH [BOM_cte](a, b) AS (`), and the CTE name
        # pattern didn't allow for the list — uspGetBillOfMaterials was shown
        # reading a table called BOM_cte.
        definition = """CREATE PROCEDURE [dbo].[uspGetBillOfMaterials] @StartProductID [int] AS
BEGIN
    WITH [BOM_cte]([ProductAssemblyID], [ComponentID], [BOMLevel])
    AS (
        SELECT b.[ProductAssemblyID], b.[ComponentID], 0
        FROM [Production].[BillOfMaterials] b
        UNION ALL
        SELECT b.[ProductAssemblyID], b.[ComponentID], [BOMLevel] + 1
        FROM [BOM_cte] cte INNER JOIN [Production].[BillOfMaterials] b ON b.[ProductAssemblyID] = cte.[ComponentID]
    ), second_cte (x) AS (SELECT 1 AS x)
    SELECT b.[ProductAssemblyID], p.[Name] FROM [BOM_cte] b
    INNER JOIN [Production].[Product] p ON b.[ComponentID] = p.[ProductID]
    CROSS JOIN second_cte
END"""
        result = analyse_definition(definition, "mssql")
        reads = [r.lower() for r in result["reads"]]
        self.assertFalse([r for r in reads if "bom_cte" in r or "second_cte" in r], reads)
        self.assertEqual(len(reads), 2, reads)

    def test_update_alias_is_mapped_to_the_table_declared_in_the_same_statement(self):
        result = analyse_definition("UPDATE o SET o.x = 1 FROM sales.orders o WHERE o.id = 2", "mssql")
        self.assertEqual(result["writes"], ["sales.orders"])

    def test_postgres_function_body_inside_dollar_quotes_is_analysed(self):
        result = analyse_definition(PG_FUNCTION, "postgresql")
        self.assertEqual(result["reads"], ["public.orders", "public.items"])
        self.assertEqual(result["writes"], ["public.order_stats", "public.old_orders"])
        self.assertEqual(result["calls"], ["public.other_proc"])

    def test_plpgsql_select_into_assigns_a_variable_not_a_table(self):
        result = analyse_definition(PG_FUNCTION, "postgresql")
        self.assertNotIn("v", result["writes"])

    def test_for_update_and_on_conflict_do_update_are_not_writes(self):
        result = analyse_definition(PG_FUNCTION, "postgresql")
        self.assertNotIn("public.items", result["writes"])
        self.assertNotIn("SET", result["writes"])

    def test_function_calls_in_from_are_not_tables(self):
        result = analyse_definition(PG_FUNCTION, "postgresql")
        self.assertNotIn("generate_series", result["reads"])
        self.assertNotIn("created_at", result["reads"])

    def test_view_definition_reads_and_ctes_are_skipped(self):
        sql = "WITH recent AS (SELECT * FROM sales.orders) SELECT * FROM recent r JOIN customers c ON c.id = r.cid"
        result = analyse_definition(sql, "postgresql")
        self.assertEqual(result["reads"], ["sales.orders", "customers"])
        self.assertEqual(result["writes"], [])
        self.assertEqual(result["warnings"], [])

    def test_postgres_temporary_tables_are_left_out(self):
        sql = (
            "CREATE TEMP TABLE scratch AS SELECT 1; INSERT INTO scratch SELECT id FROM public.orders; "
            "INSERT INTO public.totals SELECT * FROM scratch"
        )
        result = analyse_definition(sql, "postgresql")
        self.assertEqual(result["writes"], ["public.totals"])
        self.assertEqual(result["reads"], ["public.orders"])

    def test_create_table_is_a_write(self):
        result = analyse_definition("CREATE TABLE dw.copy AS SELECT * FROM src.t", "postgresql")
        self.assertEqual(result["writes"], ["dw.copy"])
        self.assertEqual(result["reads"], ["src.t"])

    def test_dynamic_sql_is_reported_not_guessed(self):
        tsql = analyse_definition("DECLARE @s nvarchar(max) = 'DELETE FROM t'; EXEC sp_executesql @s;", "mssql")
        self.assertEqual(tsql["writes"], [])
        self.assertTrue(any("Dynamic SQL" in w for w in tsql["warnings"]))
        exec_paren = analyse_definition("EXEC('SELECT * FROM x')", "mssql")
        self.assertTrue(any("Dynamic SQL" in w for w in exec_paren["warnings"]))
        pg = analyse_definition("BEGIN EXECUTE format('TRUNCATE %I', tbl); END", "postgresql")
        self.assertEqual(pg["writes"], [])
        self.assertTrue(any("Dynamic SQL" in w for w in pg["warnings"]))

    def test_trigger_events_are_not_writes(self):
        result = analyse_definition(
            "CREATE TRIGGER trg ON dbo.t AFTER INSERT, DELETE AS BEGIN INSERT INTO dbo.audit SELECT * FROM inserted END",
            "mssql",
        )
        self.assertEqual(result["writes"], ["dbo.audit"])

    def test_missing_definition_is_a_warning(self):
        result = analyse_definition("", "mssql")
        self.assertEqual((result["reads"], result["writes"]), ([], []))
        self.assertIn("No definition available", result["warnings"][0])

    def test_strip_keeps_quoted_identifiers(self):
        self.assertEqual(
            strip_literals_and_comments("SELECT 'a''b' FROM [x y].\"z\" -- c", "mssql"),
            "SELECT '' FROM [x y].\"z\"  ",
        )


class RoutinesQueryTests(TestCase):
    """The catalog query each dialect sends — checked without a connection."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("rq")
        self.pg = make_datasource(self.project, self.owner)
        self.mssql = DataSource.objects.create(
            project=self.project,
            db_type=DBType.objects.get(code="mssql"),
            name="mssql",
            host="x",
            port=1433,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.api = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="rest_api"), name="api", created_by=self.owner
        )

    def test_postgres_query_reads_views_and_function_definitions(self):
        connector = get_connector(self.pg)
        self.assertIsInstance(connector, PostgresConnector)
        self.assertTrue(connector.supports_routines)
        sql = connector.routines_query()
        for fragment in ("pg_get_viewdef", "pg_get_functiondef", "pg_get_function_identity_arguments", "prokind"):
            self.assertIn(fragment, sql)
        validate_read_only_select(sql)  # goes through the guarded path as is

    def test_mssql_query_reads_sql_modules(self):
        connector = get_connector(self.mssql)
        self.assertIsInstance(connector, MssqlConnector)
        sql = connector.routines_query()
        self.assertIn("sys.sql_modules", sql)
        self.assertIn("('V', 'P', 'FN', 'IF', 'TF')", sql)
        self.assertIn("is_ms_shipped = 0", sql)
        validate_read_only_select(sql)

    def test_list_routines_goes_through_run_read_only_query(self):
        connector = get_connector(self.pg)
        rows = {"columns": [], "rows": [["public", "v", "view", "", "SELECT 1"]], "row_count": 1, "truncated": False}
        with patch.object(PostgresConnector, "_execute_read_only", return_value=rows) as execute:
            result = connector.list_routines()
        execute.assert_called_once()
        self.assertEqual(
            result,
            {
                "routines": [
                    {"schema_name": "public", "name": "v", "kind": "view", "signature": "", "definition": "SELECT 1"}
                ],
                "truncated": False,
            },
        )

    def test_api_and_unknown_engines_are_unsupported(self):
        api = get_connector(self.api)
        self.assertFalse(api.supports_routines)
        self.assertIsNone(api.routines_query())
        with self.assertRaises(NotImplementedError):
            api.list_routines()
        generic = SqlConnector(self.pg)
        self.assertFalse(generic.supports_routines)
        with self.assertRaises(NotImplementedError):
            generic.list_routines()


def _fetched(*routines, truncated=False):
    return {
        "routines": [
            {"schema_name": s, "name": n, "kind": k, "signature": sig, "definition": d} for s, n, k, sig, d in routines
        ],
        "truncated": truncated,
    }


class ScanTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("scan")
        self.datasource = make_datasource(self.project, self.owner)

    def scan(self, fetched=None, error=None):
        with patch.object(PostgresConnector, "list_routines") as list_routines:
            if error:
                list_routines.side_effect = error
            else:
                list_routines.return_value = fetched
            return scan_datasource_routines(self.datasource)

    def test_scan_stores_analysed_routines(self):
        scan = self.scan(
            _fetched(
                ("public", "v_orders", "view", "", "SELECT * FROM public.orders"),
                ("public", "load", "procedure", "", "BEGIN INSERT INTO public.totals SELECT 1 FROM public.orders; END"),
            )
        )
        self.assertEqual((scan.status, scan.routine_count), (RoutineScan.Status.SUCCESS, 2))
        load = SourceRoutine.objects.get(name="load")
        self.assertEqual(load.tables_written, ["public.totals"])
        self.assertEqual(load.tables_read, ["public.orders"])

    def test_rescan_keeps_ids_updates_and_drops_stale(self):
        self.scan(
            _fetched(("public", "a", "view", "", "SELECT * FROM x"), ("public", "b", "view", "", "SELECT * FROM y"))
        )
        a_id = SourceRoutine.objects.get(name="a").id
        self.scan(_fetched(("public", "a", "view", "", "SELECT * FROM z")))
        a = SourceRoutine.objects.get(name="a")
        self.assertEqual(a.id, a_id)
        self.assertEqual(a.tables_read, ["z"])
        self.assertFalse(SourceRoutine.objects.filter(name="b").exists())

    def test_overloads_are_kept_apart_by_signature(self):
        self.scan(
            _fetched(
                ("public", "f", "function", "integer", "SELECT 1"),
                ("public", "f", "function", "text", "SELECT 2"),
            )
        )
        self.assertEqual(SourceRoutine.objects.filter(name="f").count(), 2)

    def test_failure_is_recorded_and_keeps_previous_routines(self):
        self.scan(_fetched(("public", "a", "view", "", "SELECT 1")))
        scan = self.scan(error=RuntimeError("connection refused"))
        self.assertEqual(scan.status, RoutineScan.Status.FAILED)
        self.assertEqual(scan.error, "connection refused")
        self.assertTrue(SourceRoutine.objects.filter(name="a").exists())

    def test_truncation_is_recorded(self):
        scan = self.scan(_fetched(("public", "a", "view", "", "SELECT 1"), truncated=True))
        self.assertTrue(scan.truncated)

    def test_payload_resolves_against_the_catalog_never_guessing(self):
        orders = make_table(self.datasource, "orders", schema_name="sales")
        make_table(self.datasource, "items", schema_name="sales")
        make_table(self.datasource, "items", schema_name="archive")
        view_table = make_table(self.datasource, "v_orders", schema_name="sales")
        self.scan(_fetched(("sales", "v_orders", "view", "", "SELECT * FROM sales.orders JOIN items ON 1=1 JOIN nope ON 1=1")))
        routine = SourceRoutine.objects.get()
        payload = routine_payload(routine, catalog_index(self.datasource))
        self.assertEqual(payload["table_id"], view_table.id)
        self.assertEqual(
            payload["reads"],
            [
                {"reference": "sales.orders", "status": "resolved", "table_id": orders.id, "table": "sales.orders"},
                {"reference": "items", "status": "ambiguous", "table_id": None, "table": None},
                {"reference": "nope", "status": "unresolved", "table_id": None, "table": None},
            ],
        )
        self.assertNotIn("definition", payload)


class RoutineApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("rapi")
        self.datasource = make_datasource(self.project, self.owner)
        self.viewer = self.member("rviewer", UserProjectRole.Role.VIEWER)
        self.sql_dev = self.member("rsqldev", UserProjectRole.Role.SQL_DEV)
        self.outsider = User.objects.create_user(username="routsider", email="ro@example.com", password="pw123456789")
        make_table(self.datasource, "orders")
        with patch.object(PostgresConnector, "list_routines") as list_routines:
            list_routines.return_value = _fetched(
                ("public", "v_orders", "view", "", "SELECT * FROM orders"),
                ("public", "load", "procedure", "", "BEGIN INSERT INTO public.totals SELECT * FROM orders; END"),
            )
            scan_datasource_routines(self.datasource)
        self.view = SourceRoutine.objects.get(name="v_orders")

    def member(self, username, role):
        user = User.objects.create_user(username=username, email=f"{username}@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=user, organization=self.org, role=OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=user, project=self.project, role=role)
        return user

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_viewer_lists_routines_without_definitions(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/routines/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["scan"]["status"], "success")
        self.assertTrue(response.data["scan"]["supported"])
        names = [r["name"] for r in response.data["routines"]]
        self.assertEqual(names, ["load", "v_orders"])
        self.assertNotIn("definition", response.data["routines"][0])
        load = response.data["routines"][0]
        self.assertEqual([w["reference"] for w in load["writes"]], ["public.totals"])
        self.assertEqual(load["reads"][0]["status"], "resolved")

    def test_detail_serves_the_definition(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/routines/{self.view.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["definition"], "SELECT * FROM orders")
        self.assertEqual(response.data["datasource"], self.datasource.name)

    def test_viewer_cannot_scan(self):
        self.auth_as(self.viewer)
        with patch("apps.sqldev.views.scan_routines_task.delay") as delay:
            response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/routines/scan/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        delay.assert_not_called()

    def test_sql_dev_queues_a_scan(self):
        self.auth_as(self.sql_dev)
        with patch("apps.sqldev.views.scan_routines_task.delay") as delay:
            response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/routines/scan/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["status"], "queued")
        delay.assert_called_once_with(self.datasource.id)
        self.assertEqual(RoutineScan.objects.get(datasource=self.datasource).requested_by, self.sql_dev)

    def test_scan_of_an_api_datasource_is_refused(self):
        api = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="rest_api"), name="api", created_by=self.owner
        )
        self.auth_as(self.sql_dev)
        with patch("apps.sqldev.views.scan_routines_task.delay") as delay:
            response = self.client.post(f"/api/v1/datasources/{api.id}/routines/scan/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "routines_unsupported")
        delay.assert_not_called()

    def test_outsider_gets_404_everywhere(self):
        self.auth_as(self.outsider)
        with patch("apps.sqldev.views.scan_routines_task.delay") as delay:
            for method, url in (
                ("get", f"/api/v1/datasources/{self.datasource.id}/routines/"),
                ("post", f"/api/v1/datasources/{self.datasource.id}/routines/scan/"),
                ("get", f"/api/v1/routines/{self.view.id}/"),
            ):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, url)
        delay.assert_not_called()

    def test_project_lineage_adds_routines_and_keeps_existing_keys(self):
        QueryExec.objects.create(
            project=self.project, datasource=self.datasource, source_sql="SELECT * FROM orders",
            status=QueryExec.Status.FINAL,
        )
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/lineage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data), {"kpis", "queries", "routines", "routine_scans"})
        self.assertEqual([t["table"] for t in response.data["queries"][0]["tables"]], ["public.orders"])
        routines = {r["name"]: r for r in response.data["routines"]}
        self.assertEqual(set(routines), {"load", "v_orders"})
        self.assertEqual(routines["load"]["datasource"], self.datasource.name)
        self.assertEqual([w["reference"] for w in routines["load"]["writes"]], ["public.totals"])
        self.assertNotIn("definition", routines["load"])
        self.assertEqual(
            [(s["datasource_id"], s["supported"], s["status"]) for s in response.data["routine_scans"]],
            [(self.datasource.id, True, "success")],
        )


class LivePostgresRoutineTests(TransactionTestCase):
    """Reads real views and functions from a real PostgreSQL — the test
    database itself, as `catalog.tests.IntrospectionAndProfilingTests` does.
    TransactionTestCase so the fixture objects are committed and visible to
    the connector's own connection."""

    serialized_rollback = True

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS routine_fixture CASCADE")
            cursor.execute("CREATE SCHEMA routine_fixture")
            cursor.execute("CREATE TABLE routine_fixture.orders (id SERIAL PRIMARY KEY, amount NUMERIC)")
            cursor.execute("CREATE TABLE routine_fixture.order_totals (total NUMERIC)")
            cursor.execute(
                "CREATE VIEW routine_fixture.big_orders AS SELECT id, amount FROM routine_fixture.orders "
                "WHERE amount > 100"
            )
            cursor.execute(
                """
                CREATE FUNCTION routine_fixture.refresh_totals(p_min numeric) RETURNS void
                LANGUAGE plpgsql AS $$
                BEGIN
                  DELETE FROM routine_fixture.order_totals;
                  INSERT INTO routine_fixture.order_totals (total)
                  SELECT sum(amount) FROM routine_fixture.orders WHERE amount > p_min;
                END;
                $$
                """
            )
            cursor.execute(
                "CREATE PROCEDURE routine_fixture.purge() LANGUAGE sql AS $$ "
                "DELETE FROM routine_fixture.orders WHERE amount IS NULL $$"
            )
            cursor.execute("INSERT INTO routine_fixture.orders (amount) VALUES (10), (500)")

        _, owner, project = make_project("liveroutines")
        self.datasource = DataSource.objects.create(
            project=project,
            db_type=DBType.objects.get(code="postgresql"),
            name="test-pg",
            # The test database itself, wherever it runs (compose: "postgres", CI: localhost).
            host=connection.settings_dict["HOST"] or "postgres",
            port=int(connection.settings_dict["PORT"] or 5432),
            database_name=connection.settings_dict["NAME"],
            username=connection.settings_dict["USER"] or "postgres",
            password_encrypted=connection.settings_dict["PASSWORD"] or "postgres",
            created_by=owner,
        )

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS routine_fixture CASCADE")

    def test_list_routines_reads_views_functions_and_procedures(self):
        result = get_connector(self.datasource).list_routines()
        ours = {
            (r["name"], r["kind"]): r for r in result["routines"] if r["schema_name"] == "routine_fixture"
        }
        self.assertEqual(
            set(ours), {("big_orders", "view"), ("refresh_totals", "function"), ("purge", "procedure")}
        )
        self.assertIn("routine_fixture.orders", ours[("big_orders", "view")]["definition"])
        self.assertEqual(ours[("refresh_totals", "function")]["signature"], "p_min numeric")
        self.assertIn("CREATE OR REPLACE FUNCTION", ours[("refresh_totals", "function")]["definition"])
        # Nothing from the engine's own schemas.
        self.assertFalse([r for r in result["routines"] if r["schema_name"] in ("pg_catalog", "information_schema")])

    def test_scan_analyses_what_it_read_and_executes_nothing(self):
        # The base table as the catalog knows it, so the view's columns trace to it.
        from apps.catalog.models import DsColumn, DsTable

        orders = DsTable.objects.create(datasource=self.datasource, schema_name="routine_fixture", table_name="orders")
        amount = DsColumn.objects.create(ds_table=orders, name="amount", data_type="numeric")
        DsColumn.objects.create(ds_table=orders, name="id", data_type="integer")
        scan = scan_datasource_routines(self.datasource)
        self.assertEqual(scan.status, RoutineScan.Status.SUCCESS, scan.error)
        routines = {r.name: r for r in SourceRoutine.objects.filter(datasource=self.datasource, schema_name="routine_fixture")}
        self.assertEqual(routines["big_orders"].tables_read, ["routine_fixture.orders"])
        self.assertEqual(routines["refresh_totals"].tables_written, ["routine_fixture.order_totals"])
        self.assertEqual(routines["refresh_totals"].tables_read, ["routine_fixture.orders"])
        self.assertEqual(routines["purge"].tables_written, ["routine_fixture.orders"])
        # Column lineage of the real view definition (`pg_get_viewdef` output).
        view_columns = {c["output"]: c for c in routines["big_orders"].column_lineage["columns"]}
        self.assertEqual(set(view_columns), {"id", "amount"})
        self.assertEqual(view_columns["amount"]["sources"][0]["column_id"], amount.id)
        self.assertEqual(routines["refresh_totals"].column_lineage, {})
        # The procedure and the function were read, not run.
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM routine_fixture.orders")
            self.assertEqual(cursor.fetchone()[0], 2)
            cursor.execute("SELECT count(*) FROM routine_fixture.order_totals")
            self.assertEqual(cursor.fetchone()[0], 0)
