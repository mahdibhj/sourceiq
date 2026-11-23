"""Security regressions for the catalog's newer endpoints
(docs/SECURITY_REVIEW.md): cross-organization access (IDOR) on every
project/datasource/object-scoped route added with SourceIQ, and values that
could leave a `metadata_only` source through a quality check's messages."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.datasources.models import DataExposure, DataSource, DBType
from apps.sqldev.models import QueryExec, SourceRoutine

from .models import DsColumn, DsTable, QualityCheckResult, QualityRule, TableRelation
from .quality_checks import run_rule
from .tests import make_project


def _datasource(project, owner, name="ds", exposure=DataExposure.FULL):
    return DataSource.objects.create(
        project=project, db_type=DBType.objects.get(code="postgresql"), name=name, host="db.example.com",
        port=5432, database_name="x", username="x", password_encrypted="secret-pw", created_by=owner,
        llm_data_exposure=exposure,
    )


class CrossOrganizationAccessTests(APITestCase):
    """A member of organization B — owner of their own project, so every
    permission the grid can give — reaches nothing of organization A's."""

    def setUp(self):
        _, self.owner_a, self.project_a = make_project("idora")
        _, self.owner_b, self.project_b = make_project("idorb")
        self.ds = _datasource(self.project_a, self.owner_a)
        self.table = DsTable.objects.create(datasource=self.ds, schema_name="public", table_name="orders")
        self.col = DsColumn.objects.create(ds_table=self.table, name="status", data_type="varchar")
        parent = DsTable.objects.create(datasource=self.ds, schema_name="public", table_name="customers")
        pk = DsColumn.objects.create(ds_table=parent, name="id", is_primary_key=True)
        fk = DsColumn.objects.create(ds_table=self.table, name="customer_id")
        TableRelation.objects.create(from_column=fk, to_column=pk)
        self.rule = QualityRule.objects.create(
            ds_table=self.table, column=self.col, rule_type="not_null", params={}, created_by=self.owner_a
        )
        QualityCheckResult.objects.create(
            kind=QualityCheckResult.Kind.RULE, rule=self.rule, datasource=self.ds,
            status=QualityCheckResult.Status.FAILED, violating_count=3, executed_sql="SELECT 1",
        )
        self.query_exec = QueryExec.objects.create(
            project=self.project_a, datasource=self.ds, source_sql="SELECT status FROM public.orders",
            created_by=self.owner_a,
        )
        self.routine = SourceRoutine.objects.create(
            datasource=self.ds, schema_name="public", name="v_orders", kind="view",
            definition="SELECT * FROM orders", fetched_at=timezone.now(),
        )
        self.client.force_authenticate(self.owner_b)

    def test_reads_answer_404(self):
        a = self.project_a.id
        for url in (
            f"/api/v1/projects/{a}/graph/",
            f"/api/v1/projects/{a}/profiling/",
            f"/api/v1/projects/{a}/quality-rules/",
            f"/api/v1/projects/{a}/quality-checks/",
            f"/api/v1/projects/{a}/quality/",
            f"/api/v1/projects/{a}/relations/",
            f"/api/v1/quality-rules/{self.rule.id}/",
            f"/api/v1/datasources/{self.ds.id}/routines/",
            f"/api/v1/routines/{self.routine.id}/",
            f"/api/v1/query-execs/{self.query_exec.id}/lineage/",
            f"/api/v1/datasources/{self.ds.id}/",
        ):
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

    @patch("apps.catalog.views.run_quality_checks_task.delay")
    @patch("apps.catalog.quality_checks.run_read_only_query")
    def test_writes_and_runs_answer_404_and_touch_nothing(self, run_query, queue):
        a = self.project_a.id
        for method, url, body in (
            ("post", f"/api/v1/quality-rules/{self.rule.id}/run/", {}),
            ("patch", f"/api/v1/quality-rules/{self.rule.id}/", {"is_enabled": False}),
            ("delete", f"/api/v1/quality-rules/{self.rule.id}/", None),
            ("post", f"/api/v1/datasources/{self.ds.id}/quality-checks/run/", {}),
            ("post", f"/api/v1/datasources/{self.ds.id}/routines/scan/", {}),
            ("post", f"/api/v1/projects/{a}/quality-rules/", {"ds_table": self.table.id, "rule_type": "not_null"}),
        ):
            with self.subTest(f"{method} {url}"):
                response = getattr(self.client, method)(url, body, format="json")
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        run_query.assert_not_called()
        queue.assert_not_called()
        self.rule.refresh_from_db()
        self.assertTrue(self.rule.is_enabled)

    def test_a_rule_in_my_project_cannot_target_another_organizations_table(self):
        response = self.client.post(
            f"/api/v1/projects/{self.project_b.id}/quality-rules/",
            {"ds_table": self.table.id, "column": self.col.id, "rule_type": "not_null"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(QualityRule.objects.count(), 1)

    def test_check_results_never_expose_the_datasource_secret(self):
        self.client.force_authenticate(self.owner_a)
        for url in (
            f"/api/v1/projects/{self.project_a.id}/quality-checks/",
            f"/api/v1/datasources/{self.ds.id}/",
            f"/api/v1/projects/{self.project_a.id}/datasources/",
        ):
            with self.subTest(url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertNotIn("secret-pw", response.content.decode())


class QualityCheckValueLeakTests(APITestCase):
    """A custom SQL rule chooses what its first cell holds. On a
    `metadata_only` source, neither the 'not a number' message nor a driver
    error (which quotes the offending value) may carry a value."""

    def setUp(self):
        _, self.owner, self.project = make_project("qleak")

    def _rule(self, exposure):
        ds = _datasource(self.project, self.owner, name=f"ds-{exposure}", exposure=exposure)
        table = DsTable.objects.create(datasource=ds, schema_name="public", table_name="users")
        return QualityRule.objects.create(
            ds_table=table, rule_type="custom_sql", params={"sql": "SELECT password FROM users"},
            created_by=self.owner,
        )

    @patch("apps.catalog.quality_checks.run_read_only_query")
    def test_non_numeric_result_is_never_echoed(self, run_query):
        run_query.return_value = {"columns": ["password"], "rows": [["hunter2-secret"]], "row_count": 1}
        for exposure in (DataExposure.FULL, DataExposure.METADATA_ONLY):
            result = run_rule(self._rule(exposure), self.owner)
            self.assertEqual(result.status, QualityCheckResult.Status.ERROR)
            self.assertNotIn("hunter2-secret", result.error_message)

    @patch("apps.catalog.quality_checks.run_read_only_query")
    def test_driver_error_is_withheld_at_metadata_only(self, run_query):
        run_query.side_effect = RuntimeError('invalid input syntax for type integer: "hunter2-secret"')
        result = run_rule(self._rule(DataExposure.METADATA_ONLY), self.owner)
        self.assertEqual(result.status, QualityCheckResult.Status.ERROR)
        self.assertNotIn("hunter2-secret", result.error_message)
        self.assertIn("RuntimeError", result.error_message)
        # At `full`, the user sees the driver's message (it is their data).
        result = run_rule(self._rule(DataExposure.FULL), self.owner)
        self.assertIn("hunter2-secret", result.error_message)
