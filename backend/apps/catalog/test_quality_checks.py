"""Configurable quality rules and referential-integrity checks
(`apps.catalog.quality_checks`): query building per dialect, validation, the
API's permissions, and real execution against PostgreSQL."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.datasources.models import DataExposure, DataSource, DBType
from apps.organizations.models import OrganizationMembership
from apps.projects.models import UserProjectRole

from .models import DsColumn, DsTable, QualityCheckResult, QualityRule, TableRelation
from .quality_checks import (
    HISTORY_PER_TARGET,
    RuleValidationError,
    build_orphan_queries,
    build_rule_queries,
    dialect_for,
    integrity_status,
    run_datasource_checks,
    run_orphan_check,
    run_rule,
    validate_rule,
)
from .tests import make_project

PG = dialect_for("postgresql")
MS = dialect_for("mssql")


def _flat(sql):
    return " ".join(sql.split())


def _target(schema="sales", table="orders", column="status"):
    ds_table = DsTable(id=1, schema_name=schema, table_name=table)
    col = DsColumn(id=10, ds_table=ds_table, name=column) if column else None
    return ds_table, col


def _rule(rule_type, params=None, column="status", **kwargs):
    ds_table, col = _target(column=column, **kwargs)
    return QualityRule(ds_table=ds_table, column=col, rule_type=rule_type, params=params or {})


class RuleQueryBuildingTests(SimpleTestCase):
    def test_not_null_postgresql_and_mssql(self):
        rule = _rule("not_null")
        count, sample = build_rule_queries(rule, PG)
        self.assertEqual(
            _flat(count), 'SELECT count(*) AS violations FROM "sales"."orders" WHERE "sales"."orders"."status" IS NULL'
        )
        self.assertIsNone(sample)
        count, _ = build_rule_queries(rule, MS)
        self.assertEqual(
            _flat(count),
            "SELECT count_big(*) AS violations FROM [sales].[orders] WHERE [sales].[orders].[status] IS NULL",
        )

    def test_identifiers_are_always_quoted(self):
        rule = _rule("not_null", schema='we"ird', table="Order Lines", column="select")
        count, _ = build_rule_queries(rule, PG)
        self.assertIn('FROM "we""ird"."Order Lines"', count)
        self.assertIn('"select" IS NULL', count)
        rule = _rule("not_null", schema="dbo", table="a]b", column="x")
        count, _ = build_rule_queries(rule, MS)
        self.assertIn("FROM [dbo].[a]]b]", count)

    def test_accepted_values_escape_user_values(self):
        rule = _rule("accepted_values", {"values": ["open", "O'Brien", 3]})
        count, sample = build_rule_queries(rule, PG)
        self.assertIn(
            "\"sales\".\"orders\".\"status\" IS NOT NULL AND (\"sales\".\"orders\".\"status\" NOT IN ('open', 'O''Brien', 3))",
            _flat(count),
        )
        self.assertIn("SELECT DISTINCT", sample)
        self.assertIn("LIMIT 5", sample)
        count, sample = build_rule_queries(rule, MS)
        self.assertIn("NOT IN (N'open', N'O''Brien', 3)", count)
        self.assertIn("SELECT DISTINCT TOP 5", sample)

    def test_injection_attempt_stays_inside_the_literal(self):
        rule = _rule("accepted_values", {"values": ["x'); DROP TABLE t; --"]})
        count, _ = build_rule_queries(rule, PG)
        self.assertIn("'x''); DROP TABLE t; --'", count)

    def test_range_with_one_or_two_bounds(self):
        count, _ = build_rule_queries(_rule("range", {"min": 0, "max": 100.5}), PG)
        self.assertIn('("sales"."orders"."status" < 0 OR "sales"."orders"."status" > 100.5)', _flat(count))
        count, _ = build_rule_queries(_rule("range", {"min": "2020-01-01", "max": None}), MS)
        self.assertIn("[sales].[orders].[status] < N'2020-01-01'", count)
        self.assertNotIn(">", count)

    def test_regex_uses_postgres_operator_and_keeps_backslashes(self):
        count, _ = build_rule_queries(_rule("regex", {"pattern": r"^\d{3}-[A-Z]+$"}), PG)
        self.assertIn("NOT (CAST(\"sales\".\"orders\".\"status\" AS VARCHAR) ~ E'^\\\\d{3}-[A-Z]+$')", _flat(count))
        count, _ = build_rule_queries(_rule("regex", {"pattern": "^[a-z]+$"}), PG)
        self.assertIn("~ '^[a-z]+$'", count)

    def test_like_pattern_casts_to_text(self):
        count, _ = build_rule_queries(_rule("like", {"pattern": "FR%"}), PG)
        self.assertIn("CAST(\"sales\".\"orders\".\"status\" AS VARCHAR) NOT LIKE 'FR%'", count)
        count, _ = build_rule_queries(_rule("like", {"pattern": "FR%"}), MS)
        self.assertIn("CAST([sales].[orders].[status] AS NVARCHAR(max)) NOT LIKE N'FR%'", count)

    def test_unique_counts_rows_in_duplicate_groups(self):
        count, sample = build_rule_queries(_rule("unique"), PG)
        flat = _flat(count)
        self.assertIn("SELECT coalesce(sum(duplicates.occurrences), 0) AS violations", flat)
        self.assertIn('GROUP BY "sales"."orders"."status" HAVING count(*) > 1', flat)
        self.assertIn("LIMIT 5", sample)
        count, sample = build_rule_queries(_rule("unique"), MS)
        self.assertIn("HAVING count_big(*) > 1", count)
        self.assertIn("SELECT TOP 5 duplicates.dup_value", sample)

    def test_row_count_min_counts_the_table(self):
        count, sample = build_rule_queries(_rule("row_count_min", {"min_rows": 5}, column=None), PG)
        self.assertEqual(_flat(count), 'SELECT count(*) AS row_count FROM "sales"."orders"')
        self.assertIsNone(sample)

    def test_custom_sql_runs_as_written(self):
        rule = _rule("custom_sql", {"sql": "SELECT COUNT(*) FROM t WHERE x < 0"}, column=None)
        self.assertEqual(build_rule_queries(rule, PG), ("SELECT COUNT(*) FROM t WHERE x < 0", None))

    def test_orphan_query_postgresql_and_mssql(self):
        child_table = DsTable(id=1, schema_name="sales", table_name="orders")
        parent_table = DsTable(id=2, schema_name="sales", table_name="customers")
        relation = TableRelation(
            from_column=DsColumn(ds_table=child_table, name="customer_id"),
            to_column=DsColumn(ds_table=parent_table, name="id"),
        )
        count, sample = build_orphan_queries(relation, PG)
        self.assertEqual(
            _flat(count),
            'SELECT count(*) AS orphans FROM "sales"."orders" AS child WHERE child."customer_id" IS NOT NULL '
            'AND NOT (EXISTS (SELECT 1 FROM "sales"."customers" AS parent WHERE parent."id" = child."customer_id"))',
        )
        self.assertIn("LIMIT 5", sample)
        count, sample = build_orphan_queries(relation, MS)
        self.assertIn("FROM [sales].[orders] AS child", count)
        self.assertIn("count_big(*)", count)
        self.assertIn("SELECT DISTINCT TOP 5 child.[customer_id]", sample)

    def test_one_to_many_relation_checks_the_to_side(self):
        child_table = DsTable(id=1, schema_name="s", table_name="lines")
        parent_table = DsTable(id=2, schema_name="s", table_name="orders")
        relation = TableRelation(
            from_column=DsColumn(ds_table=parent_table, name="id"),
            to_column=DsColumn(ds_table=child_table, name="order_id"),
            relation_type=TableRelation.RelationType.ONE_TO_MANY,
        )
        count, _ = build_orphan_queries(relation, PG)
        self.assertIn('FROM "s"."lines" AS child', count)
        self.assertIn('parent."id" = child."order_id"', count)


class RuleValidationTests(SimpleTestCase):
    def validate(self, rule_type, params=None, column="status", dialect="postgresql"):
        ds_table, col = _target(column=column)
        return validate_rule(rule_type, params or {}, ds_table, col, dialect)

    def test_custom_sql_must_be_read_only(self):
        for sql in ("DELETE FROM t", "SELECT 1; DROP TABLE t", "SELECT * INTO x FROM t", "UPDATE t SET a = 1"):
            with self.assertRaises(RuleValidationError, msg=sql):
                self.validate("custom_sql", {"sql": sql}, column=None)
        params = self.validate("custom_sql", {"sql": "SELECT COUNT(*) FROM t;"}, column=None)
        self.assertEqual(params, {"sql": "SELECT COUNT(*) FROM t"})

    def test_regex_refused_on_sql_server(self):
        with self.assertRaisesMessage(RuleValidationError, "SQL Server has no regular expressions"):
            self.validate("regex", {"pattern": "^a"}, dialect="mssql")
        self.assertEqual(self.validate("like", {"pattern": "a%"}, dialect="mssql"), {"pattern": "a%"})
        self.assertEqual(self.validate("regex", {"pattern": "^a"}), {"pattern": "^a"})

    def test_column_rules_need_a_column_of_the_same_table(self):
        with self.assertRaises(RuleValidationError) as ctx:
            self.validate("not_null", column=None)
        self.assertEqual(ctx.exception.field, "column")
        ds_table, _ = _target()
        stranger = DsColumn(id=99, ds_table=DsTable(id=2, schema_name="x", table_name="y"), name="c")
        with self.assertRaises(RuleValidationError):
            validate_rule("not_null", {}, ds_table, stranger, "postgresql")
        with self.assertRaises(RuleValidationError):
            self.validate("row_count_min", {"min_rows": 1})  # table rule given a column

    def test_params_are_checked_per_type(self):
        bad = [
            ("accepted_values", {"values": []}),
            ("accepted_values", {"values": [{"a": 1}]}),
            ("range", {}),
            ("range", {"min": 10, "max": 1}),
            ("range", {"min": True}),
            ("like", {"pattern": ""}),
        ]
        for rule_type, params in bad:
            with self.assertRaises(RuleValidationError, msg=(rule_type, params)):
                self.validate(rule_type, params)
        for params in ({"min_rows": -1}, {"min_rows": "3"}, {}):
            with self.assertRaises(RuleValidationError):
                self.validate("row_count_min", params, column=None)
        self.assertEqual(self.validate("accepted_values", {"values": ["a", "a", 2]}), {"values": ["a", 2]})
        self.assertEqual(self.validate("range", {"min": 1, "max": ""}), {"min": 1, "max": None})
        self.assertEqual(self.validate("not_null", {"junk": 1}), {})

    def test_structured_rules_need_a_sql_dialect(self):
        with self.assertRaises(RuleValidationError):
            self.validate("not_null", dialect="rest_api")
        self.validate("custom_sql", {"sql": "SELECT 0"}, column=None, dialect="rest_api")


def _datasource(project, owner, name="ds", **kwargs):
    defaults = dict(host="x", port=5432, database_name="x", username="x", password_encrypted="x")
    defaults.update(kwargs)
    return DataSource.objects.create(
        project=project, db_type=DBType.objects.get(code="postgresql"), name=name, created_by=owner, **defaults
    )


class QualityRulesApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("qrules")
        self.ds = _datasource(self.project, self.owner, "Sales")
        self.other_ds = _datasource(self.project, self.owner, "Ops")
        self.orders = DsTable.objects.create(datasource=self.ds, schema_name="public", table_name="orders")
        self.status_col = DsColumn.objects.create(ds_table=self.orders, name="status", data_type="varchar")
        self.customer_col = DsColumn.objects.create(ds_table=self.orders, name="customer_id", data_type="int")
        customers = DsTable.objects.create(datasource=self.ds, schema_name="public", table_name="customers")
        self.customer_pk = DsColumn.objects.create(ds_table=customers, name="id", is_primary_key=True)
        shipments = DsTable.objects.create(datasource=self.other_ds, schema_name="public", table_name="shipments")
        self.shipment_order = DsColumn.objects.create(ds_table=shipments, name="order_id")
        self.local_relation = TableRelation.objects.create(from_column=self.customer_col, to_column=self.customer_pk)
        self.cross_relation = TableRelation.objects.create(from_column=self.shipment_order, to_column=self.customer_col)

        self.viewer = User.objects.create_user(username="qrviewer", email="qrv@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

    def auth_as(self, user):
        self.client.force_authenticate(user)

    def create_rule(self, **overrides):
        payload = {
            "ds_table": self.orders.id,
            "column": self.status_col.id,
            "rule_type": "accepted_values",
            "params": {"values": ["open", "closed"]},
            "severity": "error",
            "description": "Status vocabulary",
        }
        payload.update(overrides)
        return self.client.post(f"/api/v1/projects/{self.project.id}/quality-rules/", payload, format="json")

    def test_owner_creates_lists_edits_and_deletes_a_rule(self):
        self.auth_as(self.owner)
        response = self.create_rule()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        rule_id = response.data["id"]
        self.assertEqual(response.data["created_by_username"], self.owner.username)
        self.assertEqual(response.data["table_name"], "public.orders")
        self.assertEqual(response.data["column_name"], "status")

        listed = self.client.get(f"/api/v1/projects/{self.project.id}/quality-rules/")
        self.assertEqual([row["id"] for row in listed.data], [rule_id])
        self.assertIsNone(listed.data[0]["latest_result"])
        narrowed = self.client.get(
            f"/api/v1/projects/{self.project.id}/quality-rules/", {"datasource": self.other_ds.id}
        )
        self.assertEqual(narrowed.data, [])

        patched = self.client.patch(
            f"/api/v1/quality-rules/{rule_id}/", {"is_enabled": False, "params": {"values": ["x"]}}, format="json"
        )
        self.assertEqual(patched.status_code, status.HTTP_200_OK, patched.data)
        self.assertFalse(patched.data["is_enabled"])
        self.assertEqual(patched.data["params"], {"values": ["x"]})

        moved = self.client.patch(f"/api/v1/quality-rules/{rule_id}/", {"rule_type": "unique"}, format="json")
        self.assertEqual(moved.status_code, status.HTTP_400_BAD_REQUEST)

        deleted = self.client.delete(f"/api/v1/quality-rules/{rule_id}/")
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(QualityRule.objects.exists())

    def test_validation_errors_are_400(self):
        self.auth_as(self.owner)
        response = self.create_rule(rule_type="custom_sql", column=None, params={"sql": "DELETE FROM orders"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("params", response.data["fields"])
        self.assertTrue(response.data["detail"].startswith("params: sql must be a single read-only SELECT"))
        response = self.create_rule(rule_type="not_null", column=self.shipment_order.id)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_table_of_another_project_is_refused(self):
        _, other_owner, other_project = make_project("qrother")
        foreign = DsTable.objects.create(
            datasource=_datasource(other_project, other_owner), schema_name="public", table_name="secret"
        )
        self.auth_as(self.owner)
        response = self.create_rule(ds_table=foreign.id, column=None, rule_type="row_count_min", params={"min_rows": 1})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_viewer_reads_but_cannot_create_edit_or_run(self):
        rule = QualityRule.objects.create(
            ds_table=self.orders, column=self.status_col, rule_type="not_null", created_by=self.owner
        )
        self.auth_as(self.viewer)
        self.assertEqual(
            self.client.get(f"/api/v1/projects/{self.project.id}/quality-rules/").status_code, status.HTTP_200_OK
        )
        self.assertEqual(self.create_rule().status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.patch(f"/api/v1/quality-rules/{rule.id}/", {"is_enabled": False}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(self.client.delete(f"/api/v1/quality-rules/{rule.id}/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(f"/api/v1/quality-rules/{rule.id}/run/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post(f"/api/v1/datasources/{self.ds.id}/quality-checks/run/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_non_member_gets_404_everywhere(self):
        rule = QualityRule.objects.create(ds_table=self.orders, column=self.status_col, rule_type="not_null")
        outsider = User.objects.create_user(username="qroutsider", email="qro@example.com", password="pw123456789")
        self.auth_as(outsider)
        for method, url in (
            ("get", f"/api/v1/projects/{self.project.id}/quality-rules/"),
            ("post", f"/api/v1/projects/{self.project.id}/quality-rules/"),
            ("get", f"/api/v1/projects/{self.project.id}/quality-checks/"),
            ("get", f"/api/v1/quality-rules/{rule.id}/"),
            ("post", f"/api/v1/quality-rules/{rule.id}/run/"),
            ("post", f"/api/v1/datasources/{self.ds.id}/quality-checks/run/"),
        ):
            response = getattr(self.client, method)(url)
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, url)

    @patch("apps.catalog.quality_checks.run_read_only_query")
    def test_run_one_rule_returns_and_stores_the_result(self, mock_query):
        mock_query.side_effect = [
            {"columns": ["violations"], "rows": [[2]], "row_count": 1, "truncated": False},
            {"columns": ["status"], "rows": [["pending"], ["draft"]], "row_count": 2, "truncated": False},
        ]
        rule = QualityRule.objects.create(
            ds_table=self.orders, column=self.status_col, rule_type="accepted_values", params={"values": ["open"]}
        )
        self.auth_as(self.owner)
        response = self.client.post(f"/api/v1/quality-rules/{rule.id}/run/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["status"], "failed")
        self.assertEqual(response.data["violating_count"], 2)
        self.assertEqual(response.data["sample_values"], ["pending", "draft"])
        sql, row_limit, timeout = mock_query.call_args_list[0].args[1:]
        self.assertIn("NOT IN ('open')", sql)
        self.assertEqual((row_limit, timeout), (1, 60))

        listed = self.client.get(f"/api/v1/projects/{self.project.id}/quality-rules/")
        self.assertEqual(listed.data[0]["latest_result"]["status"], "failed")

    @patch("apps.catalog.quality_checks.run_read_only_query")
    def test_metadata_only_datasource_never_reads_sample_values(self, mock_query):
        self.ds.llm_data_exposure = DataExposure.METADATA_ONLY
        self.ds.save()
        mock_query.return_value = {"columns": ["violations"], "rows": [[3]], "row_count": 1, "truncated": False}
        rule = QualityRule.objects.create(
            ds_table=self.orders, column=self.status_col, rule_type="like", params={"pattern": "A%"}
        )
        result = run_rule(rule)
        self.assertEqual((result.status, result.violating_count, result.sample_values), ("failed", 3, []))
        self.assertEqual(mock_query.call_count, 1)

    @patch("apps.catalog.views.run_quality_checks_task.delay")
    def test_run_all_queues_the_datasource_task(self, mock_delay):
        self.auth_as(self.owner)
        response = self.client.post(f"/api/v1/datasources/{self.ds.id}/quality-checks/run/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.ds.id, self.owner.id)

    def test_checks_endpoint_reports_cross_datasource_relations_as_not_checkable(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/quality-checks/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = {row["relation_id"]: row for row in response.data["relations"]}
        self.assertTrue(rows[self.local_relation.id]["checkable"])
        self.assertEqual(rows[self.local_relation.id]["child"]["column"], "customer_id")
        self.assertEqual(rows[self.local_relation.id]["parent"]["table"], "public.customers")
        self.assertFalse(rows[self.cross_relation.id]["checkable"])
        self.assertIn("Cross-datasource", rows[self.cross_relation.id]["not_checkable_reason"])

    def test_quality_endpoint_keeps_its_keys_and_adds_a_checks_summary(self):
        rule = QualityRule.objects.create(ds_table=self.orders, column=self.status_col, rule_type="not_null")
        QualityCheckResult.objects.create(
            kind="rule", rule=rule, datasource=self.ds, status="failed", violating_count=4
        )
        QualityCheckResult.objects.create(
            kind="referential_integrity", relation=self.local_relation, datasource=self.ds, status="failed",
            violating_count=1,
        )
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/quality/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for key in (
            "table_count", "profiled_count", "not_profiled", "empty_tables", "without_primary_key",
            "mostly_null", "constant_columns",
        ):
            self.assertIn(key, response.data)
        checks = response.data["checks"]
        self.assertEqual(checks["rule_count"], 1)
        self.assertEqual(checks["failed"], 2)
        self.assertEqual(checks["orphan_relations"], 1)
        self.assertEqual(checks["relations_checkable"], 1)
        self.assertEqual(checks["relations_not_checkable"], 1)
        self.assertIsNotNone(checks["last_run_at"])

    def test_history_is_bounded_per_target(self):
        rule = QualityRule.objects.create(
            ds_table=self.orders, rule_type="row_count_min", params={"min_rows": 1}
        )
        with patch("apps.catalog.quality_checks.run_read_only_query") as mock_query:
            mock_query.return_value = {"columns": ["n"], "rows": [[5]], "row_count": 1, "truncated": False}
            for _ in range(HISTORY_PER_TARGET + 3):
                run_rule(rule)
        self.assertEqual(rule.results.count(), HISTORY_PER_TARGET)


class QualityChecksLiveTests(TransactionTestCase):
    """Real execution against PostgreSQL — the test database itself, reached
    through the connector like any source (same pattern as
    `tests.IntrospectionAndProfilingTests`)."""

    serialized_rollback = True

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS qc_orders")
            cursor.execute("DROP TABLE IF EXISTS qc_customers")
            cursor.execute("CREATE TABLE qc_customers (id INTEGER PRIMARY KEY, email VARCHAR(100), country VARCHAR(2))")
            cursor.execute(
                "INSERT INTO qc_customers VALUES (1, 'a@x.io', 'FR'), (2, 'b@x.io', 'FR'), (3, 'oops', 'DE'), "
                "(4, 'b@x.io', NULL)"
            )
            # No FK constraint on purpose: the orphans are the point.
            cursor.execute("CREATE TABLE qc_orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount NUMERIC)")
            cursor.execute(
                "INSERT INTO qc_orders VALUES (10, 1, 50), (11, 2, -5), (12, 99, 20), (13, 98, 1000), (14, NULL, 10)"
            )

        _, self.owner, self.project = make_project("qclive")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=DBType.objects.get(code="postgresql"),
            name="live-pg",
            # The test database itself, wherever it runs (compose: "postgres", CI: localhost).
            host=connection.settings_dict["HOST"] or "postgres",
            port=int(connection.settings_dict["PORT"] or 5432),
            database_name=connection.settings_dict["NAME"],
            username=connection.settings_dict["USER"] or "postgres",
            password_encrypted=connection.settings_dict["PASSWORD"] or "postgres",
            created_by=self.owner,
        )
        self.customers = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="qc_customers")
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="qc_orders")
        cols = {}
        for table, names in ((self.customers, ("id", "email", "country")), (self.orders, ("id", "customer_id", "amount"))):
            for name in names:
                cols[(table.table_name, name)] = DsColumn.objects.create(ds_table=table, name=name)
        self.cols = cols

    def tearDown(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS qc_orders")
            cursor.execute("DROP TABLE IF EXISTS qc_customers")

    def rule(self, table, column, rule_type, params=None):
        return QualityRule.objects.create(
            ds_table=table,
            column=self.cols[(table.table_name, column)] if column else None,
            rule_type=rule_type,
            params=params or {},
        )

    def assertResult(self, result, status_, count, samples=None):
        self.assertEqual(result.status, status_, result.error_message)
        self.assertEqual(result.violating_count, count)
        if samples is not None:
            self.assertCountEqual(result.sample_values, samples)

    def test_column_rules_run_for_real(self):
        c = self.customers
        self.assertResult(run_rule(self.rule(c, "country", "not_null")), "failed", 1)
        self.assertResult(run_rule(self.rule(c, "id", "not_null")), "passed", 0)
        self.assertResult(run_rule(self.rule(c, "email", "unique")), "failed", 2, ["b@x.io"])
        self.assertResult(run_rule(self.rule(c, "id", "unique")), "passed", 0)
        self.assertResult(
            run_rule(self.rule(c, "country", "accepted_values", {"values": ["FR", "BE"]})), "failed", 1, ["DE"]
        )
        self.assertResult(
            run_rule(self.rule(c, "email", "regex", {"pattern": r"^[^@\s]+@[^@\s]+\.\w+$"})), "failed", 1, ["oops"]
        )
        self.assertResult(run_rule(self.rule(c, "email", "like", {"pattern": "%@%"})), "failed", 1, ["oops"])
        self.assertResult(
            run_rule(self.rule(self.orders, "amount", "range", {"min": 0, "max": 500})), "failed", 2, ["-5", "1000"]
        )
        # Numeric bounds compare numerically against an INTEGER column too.
        self.assertResult(run_rule(self.rule(c, "id", "range", {"min": 1, "max": 4})), "passed", 0)

    def test_table_rules_run_for_real(self):
        result = run_rule(self.rule(self.orders, None, "row_count_min", {"min_rows": 10}))
        self.assertResult(result, "failed", 5)
        self.assertEqual(result.observed_value, 5)
        self.assertResult(run_rule(self.rule(self.orders, None, "row_count_min", {"min_rows": 5})), "passed", 0)
        custom = self.rule(self.orders, None, "custom_sql", {"sql": "SELECT COUNT(*) FROM qc_orders WHERE amount < 0"})
        self.assertResult(run_rule(custom), "failed", 1)

    def test_source_errors_become_error_results(self):
        broken = self.rule(self.orders, None, "custom_sql", {"sql": "SELECT COUNT(*) FROM no_such_table"})
        result = run_rule(broken)
        self.assertEqual(result.status, "error")
        self.assertIn("no_such_table", result.error_message)
        # A rule stored before validation existed is refused at run time, not executed.
        QualityRule.objects.filter(pk=broken.pk).update(params={"sql": "DELETE FROM qc_orders"})
        broken.refresh_from_db()
        result = run_rule(broken)
        self.assertEqual(result.status, "error")
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM qc_orders")
            self.assertEqual(cursor.fetchone()[0], 5)

    def test_orphan_check_runs_for_real(self):
        relation = TableRelation.objects.create(
            from_column=self.cols[("qc_orders", "customer_id")], to_column=self.cols[("qc_customers", "id")]
        )
        self.assertEqual(integrity_status(relation), (True, ""))
        result = run_orphan_check(relation)
        self.assertResult(result, "failed", 2, [98, 99])
        self.assertIn("NOT (EXISTS", result.executed_sql)

    def test_run_datasource_checks_covers_enabled_rules_and_relations(self):
        self.rule(self.customers, "id", "unique")
        disabled = self.rule(self.customers, "country", "not_null")
        disabled.is_enabled = False
        disabled.save()
        TableRelation.objects.create(
            from_column=self.cols[("qc_orders", "customer_id")], to_column=self.cols[("qc_customers", "id")]
        )
        summary = run_datasource_checks(self.datasource, user=self.owner)
        self.assertEqual(summary, {"rules": 1, "relations": 1, "not_checkable": 0, "passed": 1, "failed": 1, "error": 0})
        self.assertFalse(disabled.results.exists())
        self.assertEqual(QualityCheckResult.objects.filter(triggered_by=self.owner).count(), 2)
