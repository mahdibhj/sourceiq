from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APITestCase
from sqlalchemy.dialects import mssql

from apps.datasources.models import DataExposure, DataSource, DBType
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .data_exposure import purge_stored_values
from .introspection import get_schema_preview, introspect_datasource
from .models import DsColumn, DsTable, TableRelation
from .narration import narrate_column, narrate_datasource, narrate_table, narrate_table_columns
from .profiling import (
    _SKIP_DISTINCT_TYPES,
    _SKIP_MIN_MAX_TYPES,
    _skips_distinct,
    _skips_min_max,
    _to_jsonable,
    profile_table,
)
from .relationship_interpreter import interpret_relations


def make_project(prefix="acme"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


class ReadinessTests(TestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("ready")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )

    def test_not_started_by_default(self):
        table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="t1")
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.NOT_STARTED)

    def test_draft_when_some_checks_pass(self):
        table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="t2", grain="One row per X"
        )
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.DRAFT)

    def test_ready_when_all_checks_pass(self):
        table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="t3",
            grain="One row per X",
            table_role=DsTable.TableRole.REFERENCE,
        )
        DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        table.save()
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.READY)

    def test_transactional_table_ready_with_grain_and_business_key_alone(self):
        # column_role (and the "measure identified" readiness check it used to feed)
        # was removed — a transactional table now only needs grain + a business key,
        # same as any other table_role.
        table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="t4",
            grain="One row per order line",
            table_role=DsTable.TableRole.TRANSACTION,
        )
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.DRAFT)

        DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        table.save()
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.READY)

    def test_relation_with_no_classification_yet_does_not_block_readiness(self):
        # relationship_role defaults to "unknown" until the Relationship Interpreter
        # agent or a human explicitly classifies it — at that default, it's
        # indistinguishable from "nobody's looked at it yet", so it can't block readiness.
        table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="t5",
            grain="One row per X",
            table_role=DsTable.TableRole.REFERENCE,
        )
        other = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="t6")
        col = DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        other_col = DsColumn.objects.create(ds_table=other, name="ref_id")
        TableRelation.objects.create(from_column=other_col, to_column=col, source=TableRelation.Source.GENERATED)
        table.save()
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.READY)

    def test_unvalidated_classified_relation_blocks_readiness(self):
        table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="t7",
            grain="One row per X",
            table_role=DsTable.TableRole.REFERENCE,
        )
        other = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="t8")
        col = DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        other_col = DsColumn.objects.create(ds_table=other, name="ref_id")
        relation = TableRelation.objects.create(
            from_column=other_col,
            to_column=col,
            source=TableRelation.Source.GENERATED,
            relationship_role=TableRelation.RelationshipRole.FACT_TO_DIMENSION,
        )
        table.save()
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.DRAFT)

        relation.is_validated = True
        relation.save()
        table.save()
        self.assertEqual(table.documentation_status, DsTable.DocumentationStatus.READY)


class IntrospectionAndProfilingTests(TransactionTestCase):
    """Uses a real Postgres connection (the test database itself, reached through a
    separate SQLAlchemy engine) — TransactionTestCase so the fixture table is actually
    committed and visible to that separate connection. serialized_rollback=True because
    TransactionTestCase otherwise flushes the migration-seeded DBType rows after
    every test in this class, not just the fixture table."""

    serialized_rollback = True

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS catalog_fixture_child")
            cursor.execute("DROP TABLE IF EXISTS catalog_fixture")
            cursor.execute(
                "CREATE TABLE catalog_fixture (id SERIAL PRIMARY KEY, status VARCHAR(20), amount NUMERIC, "
                "is_flagged BOOLEAN, row_guid UUID)"
            )
            cursor.execute(
                "INSERT INTO catalog_fixture (status, amount, is_flagged, row_guid) VALUES "
                "('active', 100, TRUE, '11111111-1111-1111-1111-111111111111'), "
                "('active', NULL, FALSE, '22222222-2222-2222-2222-222222222222'), "
                "('cancelled', 50, TRUE, '33333333-3333-3333-3333-333333333333')"
            )
            cursor.execute(
                "CREATE TABLE catalog_fixture_child (id SERIAL PRIMARY KEY, "
                "fixture_id INTEGER REFERENCES catalog_fixture(id))"
            )

        pg_type = DBType.objects.get(code="postgresql")
        _, owner, project = make_project("introspect")
        self.datasource = DataSource.objects.create(
            project=project,
            db_type=pg_type,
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
            cursor.execute("DROP TABLE IF EXISTS catalog_fixture_child")
            cursor.execute("DROP TABLE IF EXISTS catalog_fixture")

    def test_introspection_creates_table_and_columns(self):
        introspect_datasource(self.datasource)
        ds_table = DsTable.objects.get(datasource=self.datasource, table_name="catalog_fixture")
        self.assertEqual(ds_table.columns.count(), 5)
        self.assertTrue(ds_table.columns.get(name="id").is_primary_key)

    @patch("apps.catalog.introspection.reset_queries")
    def test_introspection_periodically_clears_the_query_log(self, mock_reset):
        # Regression test for a live incident: under DEBUG=True, Django keeps
        # every SQL query in memory for the life of a request/task — this app
        # legitimately issues one reflection query per table, so a real
        # multi-hundred-table datasource balloons memory within a *single*
        # introspection call unless something clears it periodically (the
        # Celery task_postrun reset in config/celery.py only covers the gap
        # *between* separate task executions, not within one long call).
        introspect_datasource(self.datasource)
        self.assertGreaterEqual(mock_reset.call_count, 1)

    def test_introspection_detects_foreign_keys(self):
        introspect_datasource(self.datasource)
        parent = DsTable.objects.get(datasource=self.datasource, table_name="catalog_fixture")
        child = DsTable.objects.get(datasource=self.datasource, table_name="catalog_fixture_child")
        relation = TableRelation.objects.get(from_column__ds_table=child, to_column__ds_table=parent)
        self.assertEqual(relation.source, TableRelation.Source.GENERATED)

    def test_introspection_idempotent_preserves_semantic_fields(self):
        introspect_datasource(self.datasource)
        ds_table = DsTable.objects.get(datasource=self.datasource, table_name="catalog_fixture")
        ds_table.description = "Custom description"
        ds_table.grain = "One row per fixture row"
        ds_table.save()
        status_col = ds_table.columns.get(name="status")
        status_col.description = "Order status: active or cancelled."
        status_col.save()

        introspect_datasource(self.datasource)

        ds_table.refresh_from_db()
        status_col.refresh_from_db()
        self.assertEqual(ds_table.description, "Custom description")
        self.assertEqual(ds_table.grain, "One row per fixture row")
        self.assertEqual(status_col.description, "Order status: active or cancelled.")

    def test_profiling_computes_exact_stats(self):
        introspect_datasource(self.datasource)
        ds_table = DsTable.objects.get(datasource=self.datasource, table_name="catalog_fixture")

        profile_table(ds_table)

        ds_table.refresh_from_db()
        self.assertEqual(ds_table.row_count, 3)
        self.assertIn("sample_rows", ds_table.profiling_data)

        status_col = ds_table.columns.get(name="status")
        self.assertEqual(status_col.profiling_stats["null_count"], 0)
        self.assertEqual(status_col.profiling_stats["distinct_count"], 2)
        self.assertEqual(set(status_col.profiling_stats["distinct_values"]), {"active", "cancelled"})

        amount_col = ds_table.columns.get(name="amount")
        self.assertEqual(amount_col.profiling_stats["null_count"], 1)
        self.assertEqual(float(amount_col.profiling_stats["min"]), 50.0)
        self.assertEqual(float(amount_col.profiling_stats["max"]), 100.0)

        # Regression: PostgreSQL has no built-in MIN/MAX aggregate for boolean —
        # profiling must skip it for that type rather than crash the whole query.
        flagged_col = ds_table.columns.get(name="is_flagged")
        self.assertEqual(flagged_col.profiling_stats["null_count"], 0)
        self.assertNotIn("min", flagged_col.profiling_stats)

        # Regression: a UUID column (e.g. SQL Server's rowguid/UNIQUEIDENTIFIER,
        # or Postgres UUID) comes back from the driver as a raw uuid.UUID object,
        # which isn't JSON-serializable on its own — profiling must stringify it
        # wherever it's captured (distinct_values, sample_rows), or the save
        # silently blows up. MIN/MAX are skipped for UUID entirely (like boolean)
        # since neither PostgreSQL nor a meaningful "smallest GUID" concept exist.
        guid_col = ds_table.columns.get(name="row_guid")
        self.assertNotIn("min", guid_col.profiling_stats)
        for value in guid_col.profiling_stats.get("distinct_values", []):
            self.assertIsInstance(value, str)
        for row in ds_table.profiling_data["sample_rows"]:
            self.assertIsInstance(row["row_guid"], str)

    def test_schema_preview_lists_tables_without_creating_rows(self):
        preview = get_schema_preview(self.datasource)
        public = next(s for s in preview if s["schema_name"] == "public")
        self.assertIn("catalog_fixture", public["tables"])
        self.assertIn("catalog_fixture_child", public["tables"])
        self.assertEqual(DsTable.objects.filter(datasource=self.datasource).count(), 0)

    def test_selective_introspection_only_touches_chosen_tables(self):
        introspect_datasource(self.datasource, tables=[("public", "catalog_fixture")])
        self.assertTrue(DsTable.objects.filter(datasource=self.datasource, table_name="catalog_fixture").exists())
        self.assertFalse(
            DsTable.objects.filter(datasource=self.datasource, table_name="catalog_fixture_child").exists()
        )
        # The FK from the child table can't resolve since the child was never introspected.
        self.assertEqual(TableRelation.objects.count(), 0)


class ProfilingMssqlLobTypeSkipTests(SimpleTestCase):
    """Regression test for a live bug found in Celery logs: SQL Server's legacy
    ntext/text/image columns reject DISTINCT/COUNT(DISTINCT) *and plain
    COUNT(column)* outright ("Operand data type ntext is invalid for count
    operator") — verified live against a real ntext column, which is what
    caught this the first fix missed (it only skipped DISTINCT/MIN/MAX, not
    the null_count expression, which still called COUNT(column) unconditionally
    and kept failing). Since profile_table runs one aggregate query per table,
    a single such column fails profiling for the *entire* table, not just that
    column's stats. No MSSQL service is available in this test environment
    (only Postgres, see IntrospectionAndProfilingTests above), so this
    exercises the exact type-skip predicates and null_count expression
    profile_table now uses, rather than a live query."""

    def test_ntext_text_image_xml_are_excluded_from_distinct_and_min_max(self):
        # xml joined this list after a live sweep against ~470 real tables
        # turned up the identical restriction ("Operand data type xml is
        # invalid for count operator") on AdventureWorks' HumanResources.
        # JobCandidate.Resume column.
        for mssql_type in (mssql.NTEXT(), mssql.TEXT(), mssql.IMAGE(), mssql.XML()):
            with self.subTest(mssql_type=mssql_type):
                self.assertIsInstance(mssql_type, _SKIP_DISTINCT_TYPES)
                self.assertIsInstance(mssql_type, _SKIP_MIN_MAX_TYPES)

    def test_the_lob_skip_only_applies_on_sql_server(self):
        # mssql.TEXT is sqlalchemy.TEXT itself: without the dialect check a
        # PostgreSQL `text` column lost its distinct count and min/max.
        import sqlalchemy

        # PostgreSQL reflects a `text` column as sqlalchemy.TEXT.
        self.assertFalse(_skips_distinct(sqlalchemy.TEXT(), "postgresql"))
        self.assertFalse(_skips_min_max(sqlalchemy.TEXT(), "postgresql"))
        self.assertTrue(_skips_distinct(sqlalchemy.TEXT(), "mssql"))
        self.assertTrue(_skips_min_max(sqlalchemy.TEXT(), "mssql"))
        self.assertTrue(_skips_min_max(sqlalchemy.Boolean(), "postgresql"))
        self.assertFalse(_skips_distinct(sqlalchemy.Boolean(), "postgresql"))

    def test_an_ordinary_mssql_column_type_is_not_excluded(self):
        self.assertNotIsInstance(mssql.NVARCHAR(255), _SKIP_DISTINCT_TYPES)
        self.assertNotIsInstance(mssql.NVARCHAR(255), _SKIP_MIN_MAX_TYPES)

    def test_null_count_for_skipped_types_uses_is_null_not_count(self):
        # The exact expression profile_table builds for _SKIP_DISTINCT_TYPES
        # columns (profiling.py) — compiled without a live connection, just to
        # confirm it never invokes count(column) on the ntext column, only
        # IS NULL/SUM, which SQL Server does permit on these types.
        import sqlalchemy
        from sqlalchemy import case, func

        column = sqlalchemy.column("remark", type_=mssql.NTEXT())
        expr = func.coalesce(func.sum(case((column.is_(None), 1), else_=0)), 0)
        compiled = str(expr.compile(dialect=mssql.dialect())).lower()
        self.assertNotIn("count(", compiled)
        self.assertIn("sum(", compiled)
        self.assertIn("is null", compiled)

    def test_to_jsonable_handles_bytes_and_time(self):
        # Both found live in the same MSSQL sweep that caught the xml gap
        # above: varbinary columns come back as raw bytes, and TIME columns as
        # datetime.time — neither is JSON-serializable on its own, and
        # profiling_data/profiling_stats are stored as JSONField.
        import datetime

        self.assertEqual(_to_jsonable(b"\x01\x02"), "0102")
        self.assertEqual(_to_jsonable(datetime.time(14, 30)), "14:30:00")


class CatalogAPITests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("api")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.column = DsColumn.objects.create(ds_table=self.table, name="id", is_primary_key=True)

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.architect = User.objects.create_user(
            username="architect", email="architect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_viewer_can_list_and_retrieve(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/tables/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Unpaginated by design — a plain list, not {count, results} — so the
        # introspect picker's delete-on-uncheck logic always sees every table.
        self.assertEqual(len(response.data), 1)

        response = self.client.get(f"/api/v1/tables/{self.table.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["columns"]), 1)
        self.assertIn("readiness", response.data)

    @patch("apps.catalog.views.introspect_datasource_task.delay")
    def test_viewer_cannot_trigger_introspection(self, mock_delay):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/introspect/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mock_delay.assert_not_called()

    @patch("apps.catalog.views.introspect_datasource_task.delay")
    def test_architect_can_trigger_introspection(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/introspect/",
            {"tables": [{"schema_name": "public", "table_name": "orders"}]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.datasource.id, [["public", "orders"]])
        # "orders" (self.table) is the only existing table and it was selected —
        # nothing to delete.
        self.assertEqual(response.data["deleted_count"], 0)

    @patch("apps.catalog.views.introspect_datasource_task.delay")
    def test_introspection_requires_tables(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/introspect/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_delay.assert_not_called()

    @patch("apps.catalog.views.introspect_datasource_task.delay")
    def test_introspection_deletes_unselected_existing_tables(self, mock_delay):
        other_table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="customers"
        )
        other_column = DsColumn.objects.create(ds_table=other_table, name="id", is_primary_key=True)
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="products")
        self.auth_as(self.architect)

        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/introspect/",
            {"tables": [{"schema_name": "public", "table_name": "orders"}]},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["deleted_count"], 2)
        self.assertFalse(DsTable.objects.filter(id=other_table.id).exists())
        self.assertFalse(DsTable.objects.filter(datasource=self.datasource, table_name="products").exists())
        self.assertFalse(DsColumn.objects.filter(id=other_column.id).exists())  # cascades
        self.assertTrue(DsTable.objects.filter(id=self.table.id).exists())  # selected table survives
        mock_delay.assert_called_once_with(self.datasource.id, [["public", "orders"]])

    @patch("apps.catalog.views.get_schema_preview")
    def test_viewer_can_preview_schema(self, mock_preview):
        mock_preview.return_value = [{"schema_name": "public", "tables": ["orders"]}]
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/schema-preview/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["schemas"], [{"schema_name": "public", "tables": ["orders"]}])

    @patch("apps.catalog.views.get_schema_preview")
    def test_viewer_can_view_dashboard(self, mock_preview):
        mock_preview.return_value = [{"schema_name": "public", "tables": ["orders", "customers"]}]
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["schema_count"], 1)
        self.assertEqual(response.data["total_tables_in_source"], 2)
        self.assertEqual(response.data["introspected_table_count"], 1)
        self.assertEqual(response.data["profiled_table_count"], 0)
        self.assertEqual(response.data["not_profiled_table_count"], 1)

    @patch("apps.catalog.views.get_schema_preview")
    def test_dashboard_survives_unreachable_datasource(self, mock_preview):
        mock_preview.side_effect = Exception("connection refused")
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["schema_count"])
        self.assertIn("connection refused", response.data["schema_preview_error"])
        self.assertEqual(response.data["introspected_table_count"], 1)

    def test_pending_descriptions_lists_only_undescribed_items(self):
        # self.table has no description/ai_description yet, self.column likewise —
        # give the table an ai_description (pending) and the column both a
        # description AND ai_description (already accepted — not pending).
        self.table.ai_description = "AI thinks this is an orders table."
        self.table.save()
        self.column.description = "Already accepted."
        self.column.ai_description = "Some draft."
        self.column.save()

        other_column = DsColumn.objects.create(
            ds_table=self.table, name="status", ai_description="AI thinks this is a status flag."
        )

        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/pending-descriptions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertEqual(len(response.data["tables"]), 1)
        self.assertEqual(response.data["tables"][0]["id"], self.table.id)
        self.assertEqual(response.data["tables"][0]["ai_description"], "AI thinks this is an orders table.")

        self.assertEqual(len(response.data["columns"]), 1)
        self.assertEqual(response.data["columns"][0]["id"], other_column.id)
        self.assertEqual(response.data["columns"][0]["name"], "status")
        # self.column is excluded — it already has a description, so it's not pending
        self.assertNotIn(self.column.id, [c["id"] for c in response.data["columns"]])

    def test_architect_can_approve_all_descriptions(self):
        self.table.ai_description = "AI thinks this is an orders table."
        self.table.save()
        pending_column = DsColumn.objects.create(
            ds_table=self.table, name="status", ai_description="AI thinks this is a status flag."
        )
        # self.column has no ai_description at all — must be left untouched (nothing to approve).
        already_accepted = DsColumn.objects.create(
            ds_table=self.table,
            name="notes",
            description="A human wrote this already.",
            description_source="manual",
            ai_description="AI's own draft, irrelevant since description is already set.",
        )
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/approve-all-descriptions/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"tables": 1, "columns": 1})

        self.table.refresh_from_db()
        self.assertEqual(self.table.description, "AI thinks this is an orders table.")
        self.assertEqual(self.table.description_source, "generated")

        pending_column.refresh_from_db()
        self.assertEqual(pending_column.description, "AI thinks this is a status flag.")
        self.assertEqual(pending_column.description_source, "generated")

        self.column.refresh_from_db()
        self.assertEqual(self.column.description, "")  # untouched — had no ai_description

        already_accepted.refresh_from_db()
        self.assertEqual(already_accepted.description, "A human wrote this already.")  # untouched — not pending

    def test_approve_all_descriptions_is_a_no_op_when_nothing_is_pending(self):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/approve-all-descriptions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"tables": 0, "columns": 0})

    def test_viewer_cannot_approve_all_descriptions(self):
        self.table.ai_description = "AI thinks this is an orders table."
        self.table.save()
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/approve-all-descriptions/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.table.refresh_from_db()
        self.assertEqual(self.table.description, "")

    @patch("apps.catalog.views.profile_table_task.delay")
    def test_architect_can_profile_all_tables(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/profile-all/", {"scope": "all"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["count"], 1)
        mock_delay.assert_called_once_with(self.table.id)

    @patch("apps.catalog.views.profile_table_task.delay")
    def test_profile_all_unprofiled_scope_skips_already_profiled(self, mock_delay):
        already_profiled = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="already_profiled", row_count=100
        )
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/profile-all/", {"scope": "unprofiled"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["count"], 1)
        mock_delay.assert_called_once_with(self.table.id)
        self.assertNotIn(already_profiled.id, [c.args[0] for c in mock_delay.call_args_list])

    @patch("apps.catalog.views.profile_table_task.delay")
    def test_viewer_cannot_trigger_profile_all(self, mock_delay):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/profile-all/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mock_delay.assert_not_called()

    @patch("apps.catalog.views.profile_table_task.delay")
    def test_architect_can_trigger_profiling(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/profile/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.table.id)

    @patch("apps.catalog.views.run_read_only_query")
    def test_quick_preview_runs_a_dialect_correct_top_n_query(self, mock_run):
        mock_run.return_value = {"columns": ["id"], "rows": [[1], [2]], "row_count": 2, "truncated": False}
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/tables/{self.table.id}/quick-preview/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"columns": ["id"], "rows": [[1], [2]], "row_count": 2, "truncated": False})
        # Postgres datasource (self.pg_type) -> LIMIT, not TOP; nothing persisted (no QueryExec involved).
        called_sql = mock_run.call_args[0][1]
        self.assertEqual(called_sql, 'SELECT * FROM "public"."orders" LIMIT 100')

    @patch("apps.catalog.views.run_read_only_query")
    def test_quick_preview_uses_top_for_mssql(self, mock_run):
        mssql_type = DBType.objects.get(code="mssql")
        mssql_ds = DataSource.objects.create(
            project=self.project,
            db_type=mssql_type,
            name="mssql-ds",
            host="x",
            port=1433,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        mssql_table = DsTable.objects.create(datasource=mssql_ds, schema_name="dbo", table_name="orders")
        mock_run.return_value = {"columns": [], "rows": [], "row_count": 0, "truncated": False}
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/tables/{mssql_table.id}/quick-preview/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        called_sql = mock_run.call_args[0][1]
        self.assertIn("SELECT TOP 100 * FROM [dbo].[orders]", called_sql)

    @patch("apps.catalog.views.run_read_only_query")
    def test_quick_preview_surfaces_driver_errors_without_a_500(self, mock_run):
        mock_run.side_effect = RuntimeError("connection refused")
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/tables/{self.table.id}/quick-preview/")

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn("connection refused", response.data["detail"])

    def test_viewer_cannot_use_quick_preview(self):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/quick-preview/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_dashboard_reports_empty_table_count(self):
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty1", row_count=0)
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty2", row_count=0)
        # self.table (row_count=None, never profiled) must not count as empty.
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["empty_table_count"], 2)

    def test_dashboard_reports_fully_null_column_count(self):
        table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="profiled", row_count=100
        )
        DsColumn.objects.create(ds_table=table, name="deprecated_field", profiling_stats={"null_count": 100})
        DsColumn.objects.create(ds_table=table, name="partially_null", profiling_stats={"null_count": 40})
        # self.column (on self.table, row_count=None — never profiled) must not count as fully null.
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/dashboard/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["fully_null_column_count"], 1)

    def test_architect_can_delete_small_tables_with_default_threshold(self):
        # No max_rows in the body — defaults to 0, the original "empty tables
        # only" behavior this feature generalized from.
        empty_table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="empty", row_count=0
        )
        empty_column = DsColumn.objects.create(ds_table=empty_table, name="id", is_primary_key=True)
        small_but_not_empty = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="small", row_count=3
        )
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertFalse(DsTable.objects.filter(id=empty_table.id).exists())
        self.assertFalse(DsColumn.objects.filter(id=empty_column.id).exists())  # cascades
        self.assertTrue(DsTable.objects.filter(id=self.table.id).exists())  # never-profiled table untouched
        self.assertTrue(DsTable.objects.filter(id=small_but_not_empty.id).exists())  # above the default threshold

    def test_architect_can_delete_small_tables_with_a_custom_threshold(self):
        small_table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="small", row_count=5
        )
        bigger_table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="bigger", row_count=6
        )
        self.auth_as(self.architect)

        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/", {"max_rows": 5}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertFalse(DsTable.objects.filter(id=small_table.id).exists())
        self.assertTrue(DsTable.objects.filter(id=bigger_table.id).exists())  # exactly one over the threshold

    def test_delete_small_tables_rejects_a_negative_threshold(self):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/", {"max_rows": -1}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "max_rows_invalid")

    def test_delete_small_tables_rejects_a_non_numeric_threshold(self):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/", {"max_rows": "abc"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "max_rows_invalid")

    def test_delete_small_tables_never_profiled_table_is_untouched(self):
        # self.table has row_count=None (never profiled) — not "small," just unknown.
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/")
        self.assertEqual(response.data["count"], 0)
        self.assertTrue(DsTable.objects.filter(id=self.table.id).exists())

    def test_viewer_cannot_delete_small_tables(self):
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty", row_count=0)
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/delete-small-tables/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(DsTable.objects.filter(datasource=self.datasource, row_count=0).count(), 1)

    def test_small_tables_count_preview_does_not_delete_anything(self):
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty", row_count=0)
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="small", row_count=4)
        self.auth_as(self.architect)

        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/small-tables-count/?max_rows=4")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(DsTable.objects.filter(datasource=self.datasource).count(), 3)  # nothing deleted

    def test_small_tables_count_defaults_to_zero(self):
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty", row_count=0)
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="small", row_count=4)
        self.auth_as(self.architect)

        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/small-tables-count/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_viewer_cannot_edit_table(self):
        self.auth_as(self.viewer)
        response = self.client.patch(f"/api/v1/tables/{self.table.id}/", {"grain": "One row per order"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_architect_can_edit_table_and_accept_ai_description(self):
        self.table.ai_description = "AI's current opinion."
        self.table.save()
        self.auth_as(self.architect)
        response = self.client.patch(
            f"/api/v1/tables/{self.table.id}/",
            {"description": self.table.ai_description, "description_source": "generated"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["description"], "AI's current opinion.")
        self.assertEqual(response.data["description_source"], "generated")

    def test_column_percentages_computed(self):
        self.table.row_count = 200
        self.table.save()
        self.column.profiling_stats = {"null_count": 20, "distinct_count": 100}
        self.column.save()

        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/tables/{self.table.id}/")
        column_data = next(c for c in response.data["columns"] if c["id"] == self.column.id)
        self.assertEqual(column_data["null_percentage"], 10.0)
        self.assertEqual(column_data["distinct_percentage"], 50.0)

    def test_create_manual_relation_and_validate(self):
        other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        other_column = DsColumn.objects.create(ds_table=other_table, name="order_id")

        self.auth_as(self.architect)
        response = self.client.post(
            "/api/v1/relations/",
            {"from_column": other_column.id, "to_column": self.column.id, "relation_type": "many_to_one"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["source"], "manual")

        relation_id = response.data["id"]
        response = self.client.patch(
            f"/api/v1/relations/{relation_id}/",
            {"is_validated": True, "relationship_role": "fact_to_dimension"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_validated"])

    def test_validate_all_marks_every_relation_touching_the_table(self):
        other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        other_column = DsColumn.objects.create(ds_table=other_table, name="order_id")
        outgoing = TableRelation.objects.create(from_column=other_column, to_column=self.column)

        third_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="shipments")
        third_column = DsColumn.objects.create(ds_table=third_table, name="order_id")
        incoming = TableRelation.objects.create(from_column=self.column, to_column=third_column)

        unrelated_column = DsColumn.objects.create(ds_table=other_table, name="unrelated")
        unrelated = TableRelation.objects.create(from_column=unrelated_column, to_column=third_column)

        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/relations/validate-all/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["updated"], 2)

        outgoing.refresh_from_db()
        incoming.refresh_from_db()
        unrelated.refresh_from_db()
        self.assertTrue(outgoing.is_validated)
        self.assertTrue(incoming.is_validated)
        self.assertFalse(unrelated.is_validated)  # doesn't touch self.table at all

    def test_validate_all_recomputes_readiness_for_both_sides(self):
        self.table.grain = "One row per order"
        self.table.table_role = DsTable.TableRole.TRANSACTION
        self.table.save()
        other_table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="customers",
            grain="One row per customer",
            table_role=DsTable.TableRole.REFERENCE,
        )
        other_column = DsColumn.objects.create(ds_table=other_table, name="id", is_primary_key=True)
        relation = TableRelation.objects.create(
            from_column=self.column,
            to_column=other_column,
            relationship_role=TableRelation.RelationshipRole.FACT_TO_DIMENSION,
        )
        self.table.save()
        other_table.save()
        self.assertEqual(self.table.documentation_status, DsTable.DocumentationStatus.DRAFT)
        self.assertEqual(other_table.documentation_status, DsTable.DocumentationStatus.DRAFT)

        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/relations/validate-all/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.table.refresh_from_db()
        other_table.refresh_from_db()
        relation.refresh_from_db()
        self.assertTrue(relation.is_validated)
        self.assertEqual(self.table.documentation_status, DsTable.DocumentationStatus.READY)
        self.assertEqual(other_table.documentation_status, DsTable.DocumentationStatus.READY)

    def test_validate_all_is_idempotent(self):
        other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        other_column = DsColumn.objects.create(ds_table=other_table, name="order_id")
        TableRelation.objects.create(from_column=other_column, to_column=self.column, is_validated=True)

        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/relations/validate-all/")
        self.assertEqual(response.data["updated"], 0)

    def test_viewer_cannot_validate_all(self):
        other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        other_column = DsColumn.objects.create(ds_table=other_table, name="order_id")
        relation = TableRelation.objects.create(from_column=other_column, to_column=self.column)

        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/relations/validate-all/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        relation.refresh_from_db()
        self.assertFalse(relation.is_validated)

    def test_query_configs_crud(self):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/query-configs/",
            {"name": "row counts", "purpose": "profiling", "query_text": "SELECT 1"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/query-configs/")
        self.assertEqual(response.data["count"], 1)

    def test_csv_import_creates_relations(self):
        other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        DsColumn.objects.create(ds_table=other_table, name="order_id")

        import io

        csv_content = "from_schema,from_table,from_column,to_schema,to_table,to_column\n"
        csv_content += "public,order_items,order_id,public,orders,id\n"
        csv_file = io.BytesIO(csv_content.encode("utf-8"))
        csv_file.name = "relations.csv"

        self.auth_as(self.architect)
        response = self.client.post(
            "/api/v1/relations/import/", {"datasource_id": self.datasource.id, "file": csv_file}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["created"], 1)
        self.assertEqual(
            TableRelation.objects.filter(source=TableRelation.Source.IMPORTED).count(), 1
        )


class DataSourceCatalogExportAPITests(APITestCase):
    """Covers DataSourceCatalogExportView —
    Agents Studio's Catalog Data node config picks a subset of ds/tables/
    columns/relations, and Agents Workspace's execution view's "See all
    data" link fetches exactly that subset from this endpoint."""

    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("export")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="super-secret",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.column = DsColumn.objects.create(ds_table=self.table, name="id", is_primary_key=True)
        self.other_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        other_column = DsColumn.objects.create(ds_table=self.other_table, name="order_id")
        TableRelation.objects.create(from_column=other_column, to_column=self.column)

        self.viewer = User.objects.create_user(username="expviewer", email="expviewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.url = f"/api/v1/datasources/{self.datasource.id}/catalog-export/"

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_no_groups_returns_empty_object(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})

    def test_ds_group_is_atomic_and_never_leaks_the_password(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "ds"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data.keys()), {"datasource"})
        self.assertEqual(response.data["datasource"]["id"], self.datasource.id)
        self.assertNotIn("password", response.data["datasource"])
        self.assertNotIn("password_encrypted", response.data["datasource"])
        self.assertNotIn("super-secret", str(response.data))

    def test_tables_group_is_a_flat_list_without_nested_columns(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "tables"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data.keys()), {"tables"})
        self.assertEqual(len(response.data["tables"]), 2)
        self.assertNotIn("columns", response.data["tables"][0])

    def test_columns_group_is_a_flat_list_not_nested_under_tables(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "columns"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data.keys()), {"columns"})
        self.assertEqual(len(response.data["columns"]), 2)

    def test_relations_group(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "relations"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data.keys()), {"relations"})
        self.assertEqual(len(response.data["relations"]), 1)

    def test_relations_group_includes_raw_from_to_table_ids(self):
        # For Agents Studio's Catalog Data Filter — a relation only stores
        # from_column/to_column FKs directly,
        # so the table id itself is one hop further via each column's own
        # ds_table, same as from_table_name/to_table_name already resolve.
        # setUp's relation is from other_table's column to self.table's
        # column, so the two ids are deliberately different here — proves
        # each side resolves to its own table, not just always the same one.
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "relations"})
        relation = response.data["relations"][0]
        self.assertEqual(relation["from_table_id"], self.other_table.id)
        self.assertEqual(relation["to_table_id"], self.table.id)

    def test_multiple_groups_at_once(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "ds,tables"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data.keys()), {"datasource", "tables"})

    def test_unknown_group_is_rejected(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url, {"groups": "ds,bogus"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_viewer_can_read_the_export(self):
        # Read-only endpoint — `view` on the module allows any project member to
        # GET, same as every other catalog read endpoint (dashboard, tables).
        self.auth_as(self.viewer)
        response = self.client.get(self.url, {"groups": "ds,tables,columns,relations"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class NarrationTests(TestCase):
    def setUp(self):
        pg_type = DBType.objects.get(code="postgresql")
        _, self.owner, self.project = make_project("narrate")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="orders", row_count=100
        )
        self.id_col = DsColumn.objects.create(ds_table=self.table, name="id", is_primary_key=True)
        self.status_col = DsColumn.objects.create(
            ds_table=self.table, name="status", profiling_stats={"distinct_count": 2, "distinct_values": ["a", "b"]}
        )

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_writes_fields(self, mock_generate):
        mock_generate.return_value = {
            "description": "Orders placed by customers.",
            "grain": "One row per order",
            "business_entity": "Order",
            "table_role": "transaction",
            "freshness": "daily",
        }
        narrate_table(self.table)
        self.table.refresh_from_db()
        self.assertEqual(self.table.ai_description, "Orders placed by customers.")
        self.assertEqual(self.table.grain, "One row per order")
        self.assertEqual(self.table.table_role, DsTable.TableRole.TRANSACTION)
        self.assertEqual(self.table.freshness, DsTable.Freshness.DAILY)
        # description itself must never be touched directly by the agent
        self.assertEqual(self.table.description, "")

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_excludes_fully_null_columns_from_prompt(self, mock_generate):
        # self.table.row_count == 100 (setUp) — a column profiling confirmed
        # every one of those 100 rows is null has nothing real to describe,
        # same reasoning as narrate_table_columns' bulk skip.
        DsColumn.objects.create(ds_table=self.table, name="deprecated_field", profiling_stats={"null_count": 100})
        mock_generate.return_value = {
            "description": "Orders placed by customers.",
            "grain": "One row per order",
            "business_entity": "Order",
            "table_role": "transaction",
            "freshness": "daily",
        }
        narrate_table(self.table)
        prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertNotIn("deprecated_field", prompt)
        self.assertIn("id", prompt)  # self.id_col — a real column — still present

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_invalid_enum_falls_back_to_unknown(self, mock_generate):
        mock_generate.return_value = {
            "description": "x",
            "grain": "x",
            "business_entity": "x",
            "table_role": "not_a_real_role",
            "freshness": "not_a_real_freshness",
        }
        narrate_table(self.table)
        self.table.refresh_from_db()
        self.assertEqual(self.table.table_role, DsTable.TableRole.UNKNOWN)
        self.assertEqual(self.table.freshness, DsTable.Freshness.UNKNOWN)

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_columns_all(self, mock_generate):
        mock_generate.return_value = {
            "columns": [
                {"column_id": self.id_col.id, "description": "Primary key.", "value_domain": None},
                {"column_id": self.status_col.id, "description": "Order status.", "value_domain": ["a", "b"]},
            ]
        }
        updated = narrate_table_columns(self.table)
        self.assertEqual(len(updated), 2)
        self.id_col.refresh_from_db()
        self.status_col.refresh_from_db()
        self.assertEqual(self.id_col.ai_description, "Primary key.")
        self.assertEqual(self.status_col.ai_description, "Order status.")
        self.assertEqual(self.status_col.value_domain, ["a", "b"])

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_columns_bulk_skips_fully_null_columns(self, mock_generate):
        # self.table.row_count == 100 (setUp) — a column profiling confirmed
        # every one of those 100 rows is null has nothing real to describe.
        null_col = DsColumn.objects.create(
            ds_table=self.table, name="deprecated_field", profiling_stats={"null_count": 100}
        )
        mock_generate.return_value = {
            "columns": [
                {"column_id": self.id_col.id, "description": "Primary key.", "value_domain": None},
                {"column_id": self.status_col.id, "description": "Order status.", "value_domain": ["a", "b"]},
            ]
        }
        updated = narrate_table_columns(self.table)

        self.assertEqual(len(updated), 2)
        self.assertNotIn(null_col.id, [c.id for c in updated])
        # the fully-null column was never sent to the LLM
        prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertNotIn("deprecated_field", prompt)

        null_col.refresh_from_db()
        self.assertEqual(null_col.ai_description, "No description generated — every value profiled in this column is null.")

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_table_columns_bulk_skips_llm_entirely_when_every_column_is_null(self, mock_generate):
        table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty_cols", row_count=50)
        DsColumn.objects.create(ds_table=table, name="a", profiling_stats={"null_count": 50})
        DsColumn.objects.create(ds_table=table, name="b", profiling_stats={"null_count": 50})

        updated = narrate_table_columns(table)

        self.assertEqual(updated, [])
        mock_generate.assert_not_called()
        for col in table.columns.all():
            self.assertEqual(col.ai_description, "No description generated — every value profiled in this column is null.")

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_column_explicit_selection_still_describes_a_fully_null_column(self, mock_generate):
        # An explicit single-column request (narrate_column) is a deliberate
        # human choice, not the bulk default — never filtered.
        null_col = DsColumn.objects.create(
            ds_table=self.table, name="deprecated_field", profiling_stats={"null_count": 100}
        )
        mock_generate.return_value = {"columns": [{"column_id": null_col.id, "description": "Legacy, unused."}]}

        narrate_column(null_col)

        null_col.refresh_from_db()
        self.assertEqual(null_col.ai_description, "Legacy, unused.")
        mock_generate.assert_called_once()

    def test_is_fully_null_requires_a_profiled_row_count_and_matching_null_count(self):
        from .narration import _is_fully_null

        unprofiled_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="unprofiled")
        col_on_unprofiled_table = DsColumn.objects.create(ds_table=unprofiled_table, name="x", profiling_stats={"null_count": 0})
        self.assertFalse(_is_fully_null(col_on_unprofiled_table, unprofiled_table))  # row_count is None

        unprofiled_col = DsColumn.objects.create(ds_table=self.table, name="y")
        self.assertFalse(_is_fully_null(unprofiled_col, self.table))  # no profiling_stats at all

        partially_null = DsColumn.objects.create(ds_table=self.table, name="z", profiling_stats={"null_count": 40})
        self.assertFalse(_is_fully_null(partially_null, self.table))  # 40 of 100, not all

        fully_null = DsColumn.objects.create(ds_table=self.table, name="w", profiling_stats={"null_count": 100})
        self.assertTrue(_is_fully_null(fully_null, self.table))

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_single_column_only_touches_that_column(self, mock_generate):
        mock_generate.return_value = {"columns": [{"column_id": self.status_col.id, "description": "Order status."}]}
        narrate_column(self.status_col)
        self.status_col.refresh_from_db()
        self.id_col.refresh_from_db()
        self.assertEqual(self.status_col.ai_description, "Order status.")
        self.assertEqual(self.id_col.ai_description, "")
        # the prompt sent to the model should only reference the one column requested
        prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertIn("status", prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_narrate_datasource_summarizes_tables(self, mock_generate):
        mock_generate.return_value = {"description": "An e-commerce order management datasource."}
        narrate_datasource(self.datasource)
        self.datasource.refresh_from_db()
        self.assertEqual(self.datasource.ai_description, "An e-commerce order management datasource.")

    def test_narrate_datasource_without_tables_raises(self):
        empty_ds = DataSource.objects.create(
            project=self.project,
            db_type=self.datasource.db_type,
            name="empty",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        with self.assertRaises(ValueError):
            narrate_datasource(empty_ds)


class NarrationAPITests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("narrapi")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.column = DsColumn.objects.create(ds_table=self.table, name="id", is_primary_key=True)

        self.architect = User.objects.create_user(
            username="architect", email="architect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    @patch("apps.catalog.views.narrate_datasource_task.delay")
    def test_architect_can_describe_datasource(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/narrate/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.datasource.id, None, self.architect.id)

    @patch("apps.catalog.views.narrate_table_task.delay")
    def test_viewer_cannot_describe_all_tables(self, mock_delay):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/narrate-tables/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mock_delay.assert_not_called()

    @patch("apps.catalog.views.narrate_table_task.delay")
    def test_describe_all_tables_skips_already_narrated_unless_forced(self, mock_delay):
        already_narrated = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="already", ai_description="has one"
        )
        self.auth_as(self.architect)

        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/narrate-tables/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["count"], 1)
        mock_delay.assert_called_once_with(self.table.id, None, self.architect.id)

        mock_delay.reset_mock()
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/narrate-tables/", {"force": True}, format="json"
        )
        self.assertEqual(response.data["count"], 2)
        called_table_ids = {c.args[0] for c in mock_delay.call_args_list}
        self.assertEqual(called_table_ids, {self.table.id, already_narrated.id})

    @patch("apps.catalog.views.narrate_table_columns_task.delay")
    def test_describe_datasource_columns_fans_out_per_table(self, mock_delay):
        customers = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="customers")
        DsColumn.objects.create(ds_table=customers, name="id", is_primary_key=True)
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/datasources/{self.datasource.id}/narrate-columns/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["count"], 2)

    @patch("apps.catalog.views.narrate_table_task.delay")
    def test_describe_one_table(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/narrate/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.table.id, None, self.architect.id)

    @patch("apps.catalog.views.narrate_table_columns_task.delay")
    def test_describe_all_table_columns(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/tables/{self.table.id}/narrate-columns/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.table.id, None, None, self.architect.id)

    @patch("apps.catalog.views.narrate_column_task.delay")
    def test_describe_one_column(self, mock_delay):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/columns/{self.column.id}/narrate/")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        mock_delay.assert_called_once_with(self.column.id, None, self.architect.id)


class RelationshipInterpreterTests(TestCase):
    def setUp(self):
        pg_type = DBType.objects.get(code="postgresql")
        _, self.owner, self.project = make_project("interp")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.orders = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="orders", grain="One row per order"
        )
        self.customers = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="customers"
        )
        self.customer_fk = DsColumn.objects.create(ds_table=self.orders, name="customer_id")
        self.customer_pk = DsColumn.objects.create(ds_table=self.customers, name="id", is_primary_key=True)
        self.relation = TableRelation.objects.create(
            from_column=self.customer_fk, to_column=self.customer_pk, source=TableRelation.Source.GENERATED
        )

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_classifies_relation_via_llm(self, mock_generate):
        # Documented on both sides so the undocumented-confidence-cap guardrail
        # (tested separately below) doesn't interfere with this happy-path check.
        self.orders.table_role = DsTable.TableRole.TRANSACTION
        self.orders.save()
        self.customers.table_role = DsTable.TableRole.REFERENCE
        self.customers.save()
        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "fact_to_dimension", "confidence": 0.85}]
        }
        interpret_relations(self.orders)
        self.relation.refresh_from_db()
        self.assertEqual(self.relation.relationship_role, TableRelation.RelationshipRole.FACT_TO_DIMENSION)
        self.assertEqual(float(self.relation.confidence), 0.85)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_self_referencing_forced_structurally_without_calling_llm(self, mock_generate):
        manager_fk = DsColumn.objects.create(ds_table=self.orders, name="parent_order_id")
        order_pk = DsColumn.objects.create(ds_table=self.orders, name="id", is_primary_key=True)
        self_relation = TableRelation.objects.create(from_column=manager_fk, to_column=order_pk)

        interpret_relations(self.orders)

        self_relation.refresh_from_db()
        self.assertEqual(self_relation.relationship_role, TableRelation.RelationshipRole.SELF_REFERENCING)
        self.assertEqual(self_relation.confidence, 1.0)
        # The self-referencing relation is never even shown to the model — only
        # the real (non-self-referencing) one triggers a call.
        mock_generate.assert_called_once()
        prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertNotIn("parent_order_id", prompt)

    def test_purely_self_referencing_batch_never_calls_llm(self):
        TableRelation.objects.filter(pk=self.relation.pk).delete()  # remove the one cross-table relation
        manager_fk = DsColumn.objects.create(ds_table=self.orders, name="parent_order_id")
        order_pk = DsColumn.objects.create(ds_table=self.orders, name="id", is_primary_key=True)
        TableRelation.objects.create(from_column=manager_fk, to_column=order_pk)

        with patch("apps.catalog.relationship_interpreter.generate_structured") as mock_generate:
            interpret_relations(self.orders)
            mock_generate.assert_not_called()

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_model_cannot_claim_self_referencing_on_a_real_relation(self, mock_generate):
        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "self_referencing", "confidence": 0.9}]
        }
        interpret_relations(self.orders)
        self.relation.refresh_from_db()
        # Guardrail: the model's claim is dropped outright — the relation stays
        # unknown rather than trusting a self_referencing verdict from the LLM.
        self.assertEqual(self.relation.relationship_role, TableRelation.RelationshipRole.UNKNOWN)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_confidence_hard_capped_when_table_role_undocumented(self, mock_generate):
        # Neither self.orders nor self.customers has a documented table_role.
        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "fact_to_dimension", "confidence": 0.95}]
        }
        interpret_relations(self.orders)
        self.relation.refresh_from_db()
        self.assertLessEqual(self.relation.confidence, 0.4)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_documented_sides_not_capped(self, mock_generate):
        self.orders.table_role = DsTable.TableRole.TRANSACTION
        self.orders.save()
        self.customers.table_role = DsTable.TableRole.REFERENCE
        self.customers.save()
        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "fact_to_dimension", "confidence": 0.95}]
        }
        interpret_relations(self.orders)
        self.relation.refresh_from_db()
        self.assertEqual(float(self.relation.confidence), 0.95)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_already_classified_relation_skipped_unless_forced(self, mock_generate):
        self.relation.relationship_role = TableRelation.RelationshipRole.LOOKUP
        self.relation.save()

        interpret_relations(self.orders)
        mock_generate.assert_not_called()

        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "fact_to_dimension", "confidence": 0.7}]
        }
        interpret_relations(self.orders, force=True)
        self.relation.refresh_from_db()
        self.assertEqual(self.relation.relationship_role, TableRelation.RelationshipRole.FACT_TO_DIMENSION)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_fabricated_id_from_model_is_ignored(self, mock_generate):
        mock_generate.return_value = {
            "relations": [{"id": 999999, "relationship_role": "fact_to_dimension", "confidence": 0.7}]
        }
        interpret_relations(self.orders)  # must not raise
        self.relation.refresh_from_db()
        self.assertEqual(self.relation.relationship_role, TableRelation.RelationshipRole.UNKNOWN)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_invalid_role_from_model_is_ignored(self, mock_generate):
        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "not_a_real_role", "confidence": 0.7}]
        }
        interpret_relations(self.orders)
        self.relation.refresh_from_db()
        self.assertEqual(self.relation.relationship_role, TableRelation.RelationshipRole.UNKNOWN)

    @patch("apps.catalog.relationship_interpreter.generate_structured")
    def test_ready_table_drops_to_draft_once_a_real_unvalidated_classification_exists(self, mock_generate):
        DsColumn.objects.create(ds_table=self.orders, name="id", is_primary_key=True)
        self.orders.save()
        self.assertEqual(self.orders.documentation_status, DsTable.DocumentationStatus.READY)

        mock_generate.return_value = {
            "relations": [{"id": self.relation.id, "relationship_role": "fact_to_dimension", "confidence": 0.9}]
        }
        interpret_relations(self.orders)

        self.orders.refresh_from_db()
        self.assertEqual(self.orders.documentation_status, DsTable.DocumentationStatus.DRAFT)

    def test_no_relations_is_a_no_op(self):
        lonely = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="lonely")
        self.assertEqual(interpret_relations(lonely), [])


class RelationshipInterpreterTriggerTests(TestCase):
    """Verifies the two automatic trigger points (CATALOG_APP.md): right
    after introspection, and after CSV import — no standalone button."""

    def setUp(self):
        pg_type = DBType.objects.get(code="postgresql")
        _, self.owner, self.project = make_project("interptrig")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )

    @patch("apps.catalog.tasks.interpret_relations.delay")
    @patch("apps.catalog.tasks._introspect_datasource")
    def test_introspect_task_chains_interpret_relations_per_table(self, mock_introspect, mock_delay):
        from .tasks import introspect_datasource as introspect_datasource_task

        orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="untouched")

        introspect_datasource_task(self.datasource.id, [["public", "orders"]])

        mock_introspect.assert_called_once()
        mock_delay.assert_called_once_with(orders.id)


class RelationImportTriggerAPITests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("importtrig")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.orders_id_col = DsColumn.objects.create(ds_table=self.orders, name="id", is_primary_key=True)

        self.architect = User.objects.create_user(
            username="architect", email="architect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    @patch("apps.catalog.views.interpret_relations_task.delay")
    def test_csv_import_triggers_interpretation_for_touched_tables_only(self, mock_delay):
        order_items = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="order_items")
        DsColumn.objects.create(ds_table=order_items, name="order_id")
        untouched = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="untouched")

        import io

        csv_content = (
            "from_schema,from_table,from_column,to_schema,to_table,to_column\n"
            "public,order_items,order_id,public,orders,id\n"
        )
        csv_file = io.BytesIO(csv_content.encode("utf-8"))
        csv_file.name = "relations.csv"

        self.auth_as(self.architect)
        response = self.client.post(
            "/api/v1/relations/import/", {"datasource_id": self.datasource.id, "file": csv_file}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        called_table_ids = {c.args[0] for c in mock_delay.call_args_list}
        self.assertEqual(called_table_ids, {self.orders.id, order_items.id})
        self.assertNotIn(untouched.id, called_table_ids)


class DataExposureTests(TestCase):
    """`DataSource.llm_data_exposure` is a promise made to a client about where
    their data goes, so these tests assert on the **prompt actually built** —
    not on the helper that builds it. A guarantee that only holds in the unit
    under test is not a guarantee (DATA_FLOW.md)."""

    # Values planted in the fixture below. Each is distinctive enough that
    # finding it anywhere in a prompt is unambiguous.
    CUSTOMER_NAME = "Genevieve-Marchand-SARL"
    INVOICE_TOTAL = "18422.55"
    STATUS_VALUE = "CANCELLED-BY-CLIENT"
    OLDEST_DATE = "1998-03-17"
    NEWEST_DATE = "2026-07-26"

    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("exposure")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="SAP B1",
            host="db.example.com",
            port=5432,
            database_name="sbo",
            username="reader",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="dbo",
            table_name="OINV",
            row_count=1200,
            profiling_data={
                "sample_rows": [
                    {"CardName": self.CUSTOMER_NAME, "DocTotal": self.INVOICE_TOTAL, "Canceled": "N"},
                ]
            },
        )
        self.name_col = DsColumn.objects.create(
            ds_table=self.table,
            name="CardName",
            data_type="nvarchar",
            profiling_stats={"null_count": 0, "distinct_count": 940},
        )
        self.status_col = DsColumn.objects.create(
            ds_table=self.table,
            name="Canceled",
            data_type="char",
            profiling_stats={
                "null_count": 0,
                "distinct_count": 2,
                "distinct_values": ["N", self.STATUS_VALUE],
            },
        )
        self.date_col = DsColumn.objects.create(
            ds_table=self.table,
            name="DocDate",
            data_type="date",
            profiling_stats={
                "null_count": 0,
                "distinct_count": 800,
                "min": self.OLDEST_DATE,
                "max": self.NEWEST_DATE,
            },
        )

    def set_level(self, level):
        self.datasource.llm_data_exposure = level
        self.datasource.save(update_fields=["llm_data_exposure"])
        self.table.refresh_from_db()

    def table_prompt(self, mock_generate):
        """The prompt narrate_table actually handed to the LLM client."""
        mock_generate.return_value = {"description": "d", "grain": "g", "business_entity": "e"}
        narrate_table(self.table)
        return mock_generate.call_args.kwargs["prompt"]

    def columns_prompt(self, mock_generate):
        mock_generate.return_value = {"columns": []}
        narrate_table_columns(self.table)
        return mock_generate.call_args.kwargs["prompt"]

    # --- full: today's behaviour, unchanged --------------------------------

    @patch("apps.catalog.narration.generate_structured")
    def test_full_sends_rows_and_values(self, mock_generate):
        self.set_level(DataExposure.FULL)
        prompt = self.table_prompt(mock_generate)
        self.assertIn(self.CUSTOMER_NAME, prompt)
        self.assertIn(self.STATUS_VALUE, prompt)
        self.assertIn(self.OLDEST_DATE, prompt)

    # --- no_sample_rows: no record leaves, value domains still do ----------

    @patch("apps.catalog.narration.generate_structured")
    def test_no_sample_rows_withholds_rows_but_keeps_value_domains(self, mock_generate):
        self.set_level(DataExposure.NO_SAMPLE_ROWS)
        prompt = self.table_prompt(mock_generate)
        # The record about a real customer is gone...
        self.assertNotIn(self.CUSTOMER_NAME, prompt)
        self.assertNotIn(self.INVOICE_TOTAL, prompt)
        # ...while the status column's domain, which is what makes a good
        # description of that column, is still there. That distinction is the
        # whole point of this level.
        self.assertIn(self.STATUS_VALUE, prompt)
        self.assertIn(self.OLDEST_DATE, prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_no_sample_rows_says_why_they_are_absent(self, mock_generate):
        self.set_level(DataExposure.NO_SAMPLE_ROWS)
        prompt = self.table_prompt(mock_generate)
        # "not profiled yet" would read as a gap to fill; a withheld fact must
        # announce itself as withheld.
        self.assertIn("withheld", prompt)
        self.assertNotIn("not profiled yet — no sample rows", prompt)

    # --- metadata_only: no value of any kind -------------------------------

    @patch("apps.catalog.narration.generate_structured")
    def test_metadata_only_sends_no_value_at_all(self, mock_generate):
        self.set_level(DataExposure.METADATA_ONLY)
        prompt = self.table_prompt(mock_generate)
        for value in (self.CUSTOMER_NAME, self.INVOICE_TOTAL, self.STATUS_VALUE, self.OLDEST_DATE, self.NEWEST_DATE):
            self.assertNotIn(value, prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_metadata_only_keeps_the_facts_that_are_not_values(self, mock_generate):
        self.set_level(DataExposure.METADATA_ONLY)
        prompt = self.table_prompt(mock_generate)
        # Structure and measurements stay: a count says how the data is
        # shaped without saying what it contains, and without them the agent
        # has nothing left to work from.
        self.assertIn("CardName", prompt)
        self.assertIn("nvarchar", prompt)
        self.assertIn("dbo.OINV", prompt)
        self.assertIn("distinct_count=2", prompt)
        self.assertIn("1200", prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_metadata_only_forbids_guessing(self, mock_generate):
        self.set_level(DataExposure.METADATA_ONLY)
        prompt = self.table_prompt(mock_generate)
        self.assertIn("Never state, list or guess at any value", prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_column_prompt_follows_the_same_levels(self, mock_generate):
        self.set_level(DataExposure.METADATA_ONLY)
        prompt = self.columns_prompt(mock_generate)
        self.assertNotIn(self.STATUS_VALUE, prompt)
        self.assertNotIn(self.OLDEST_DATE, prompt)
        # And it must not ask for a value_domain it just refused to provide.
        self.assertIn('Always use null for "value_domain"', prompt)

    @patch("apps.catalog.narration.generate_structured")
    def test_column_prompt_at_full_still_asks_for_value_domain(self, mock_generate):
        self.set_level(DataExposure.FULL)
        prompt = self.columns_prompt(mock_generate)
        self.assertIn(self.STATUS_VALUE, prompt)
        self.assertIn('Only set "value_domain"', prompt)

    # --- the stored data is not mutated by reading it ----------------------

    @patch("apps.catalog.narration.generate_structured")
    def test_filtering_never_mutates_what_profiling_stored(self, mock_generate):
        self.set_level(DataExposure.METADATA_ONLY)
        self.table_prompt(mock_generate)
        self.status_col.refresh_from_db()
        # The prompt saw a filtered copy; the row keeps its values until an
        # explicit purge says otherwise.
        self.assertEqual(self.status_col.profiling_stats["distinct_values"], ["N", self.STATUS_VALUE])

    # --- purge on tightening ------------------------------------------------

    def test_purge_drops_stored_values_and_keeps_measurements(self):
        tables, columns = purge_stored_values(self.datasource)
        self.assertEqual(tables, 1)
        self.assertEqual(columns, 2)  # the status column and the date column

        self.table.refresh_from_db()
        self.assertEqual(self.table.profiling_data, {})
        self.status_col.refresh_from_db()
        self.assertNotIn("distinct_values", self.status_col.profiling_stats)
        self.assertEqual(self.status_col.profiling_stats["distinct_count"], 2)
        self.date_col.refresh_from_db()
        self.assertNotIn("min", self.date_col.profiling_stats)
        self.assertNotIn("max", self.date_col.profiling_stats)
        # A column that never had a value keeps its stats untouched.
        self.name_col.refresh_from_db()
        self.assertEqual(self.name_col.profiling_stats["distinct_count"], 940)

    def test_purge_is_idempotent(self):
        purge_stored_values(self.datasource)
        self.assertEqual(purge_stored_values(self.datasource), (0, 0))

    def test_purge_leaves_another_datasource_alone(self):
        other = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="Other",
            host="h",
            port=5432,
            database_name="d",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        other_table = DsTable.objects.create(
            datasource=other, schema_name="dbo", table_name="T", profiling_data={"sample_rows": [{"a": 1}]}
        )
        purge_stored_values(self.datasource)
        other_table.refresh_from_db()
        self.assertEqual(other_table.profiling_data, {"sample_rows": [{"a": 1}]})


class DataExposureApiTests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org, self.owner, self.project = make_project("exposureapi")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="SAP B1",
            host="db.example.com",
            port=5432,
            database_name="sbo",
            username="reader",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="dbo",
            table_name="OINV",
            profiling_data={"sample_rows": [{"CardName": "Acme"}]},
        )
        DsColumn.objects.create(
            ds_table=self.table, name="Canceled", profiling_stats={"distinct_count": 2, "distinct_values": ["Y", "N"]}
        )
        self.client.force_authenticate(user=self.owner)

    def test_defaults_to_full_so_existing_datasources_do_not_change_behaviour(self):
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["llm_data_exposure"], DataExposure.FULL)

    def test_switching_to_metadata_only_purges_what_was_already_collected(self):
        response = self.client.patch(
            f"/api/v1/datasources/{self.datasource.id}/",
            {"llm_data_exposure": DataExposure.METADATA_ONLY},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.table.refresh_from_db()
        self.assertEqual(self.table.profiling_data, {})
        self.assertNotIn("distinct_values", self.table.columns.get(name="Canceled").profiling_stats)

    def test_loosening_the_level_does_not_purge(self):
        self.client.patch(
            f"/api/v1/datasources/{self.datasource.id}/",
            {"llm_data_exposure": DataExposure.NO_SAMPLE_ROWS},
            format="json",
        )
        self.table.refresh_from_db()
        # Nothing was collected under a stricter rule, so nothing is dropped —
        # the values simply stop being sent.
        self.assertEqual(self.table.profiling_data, {"sample_rows": [{"CardName": "Acme"}]})

    def test_an_invalid_level_is_refused(self):
        response = self.client.patch(
            f"/api/v1/datasources/{self.datasource.id}/",
            {"llm_data_exposure": "send_everything_please"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class QualityAssessmentTests(TestCase):
    """`apps.catalog.quality` — findings from stored profiling only."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("quality")
        self.datasource = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="postgresql"), name="ds", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )

    def test_findings(self):
        from .quality import assess_quality, project_tables

        orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders", row_count=10)
        DsColumn.objects.create(ds_table=orders, name="id", is_primary_key=True, profiling_stats={"null_count": 0})
        notes = DsColumn.objects.create(ds_table=orders, name="notes", profiling_stats={"null_count": 8})
        country = DsColumn.objects.create(ds_table=orders, name="country", profiling_stats={"distinct_count": 1})
        empty = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="empty", row_count=0)
        DsColumn.objects.create(ds_table=empty, name="x")
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="never")

        report = assess_quality(project_tables(self.project))

        self.assertEqual(report.table_count, 3)
        self.assertEqual(report.profiled_count, 2)
        self.assertEqual([row["table"] for row in report.not_profiled], ["public.never"])
        self.assertEqual([row["table"] for row in report.empty_tables], ["public.empty"])
        # `never` has no columns, so it can't be flagged for a missing key.
        self.assertEqual([row["table"] for row in report.without_primary_key], ["public.empty"])
        self.assertEqual(
            [(row["column_id"], row["null_percent"]) for row in report.mostly_null], [(notes.id, 80)]
        )
        self.assertEqual([row["column_id"] for row in report.constant_columns], [country.id])
        self.assertEqual(report.mostly_null[0]["table_id"], orders.id)


class ProjectQualityAndRelationsApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("projq")
        pg = DBType.objects.get(code="postgresql")
        self.ds1 = DataSource.objects.create(
            project=self.project, db_type=pg, name="Sales", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        self.ds2 = DataSource.objects.create(
            project=self.project, db_type=pg, name="Ops", host="x", port=5432,
            database_name="x", username="x", password_encrypted="x", created_by=self.owner,
        )
        orders = DsTable.objects.create(datasource=self.ds1, schema_name="public", table_name="orders", row_count=5)
        customers = DsTable.objects.create(datasource=self.ds1, schema_name="public", table_name="customers")
        shipments = DsTable.objects.create(datasource=self.ds2, schema_name="public", table_name="shipments")
        self.order_customer = DsColumn.objects.create(ds_table=orders, name="customer_id")
        self.customer_id = DsColumn.objects.create(ds_table=customers, name="id", is_primary_key=True)
        self.shipment_order = DsColumn.objects.create(ds_table=shipments, name="order_id")
        self.order_id = DsColumn.objects.create(ds_table=orders, name="id", is_primary_key=True)
        self.validated = TableRelation.objects.create(
            from_column=self.order_customer, to_column=self.customer_id, is_validated=True
        )
        self.pending = TableRelation.objects.create(from_column=self.shipment_order, to_column=self.order_id)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_quality_endpoint_scopes_to_datasources(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/quality/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["table_count"], 3)
        self.assertEqual(response.data["profiled_count"], 1)

        response = self.client.get(f"/api/v1/projects/{self.project.id}/quality/", {"datasource": self.ds2.id})
        self.assertEqual(response.data["table_count"], 1)
        self.assertEqual(response.data["not_profiled"][0]["datasource"], "Ops")

    def test_relations_endpoint_lists_across_datasources_with_filters(self):
        self.auth_as(self.owner)
        url = f"/api/v1/projects/{self.project.id}/relations/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({row["id"] for row in response.data}, {self.validated.id, self.pending.id})
        pending = next(row for row in response.data if row["id"] == self.pending.id)
        self.assertEqual((pending["from_datasource_name"], pending["to_datasource_name"]), ("Ops", "Sales"))

        response = self.client.get(url, {"validated": "false"})
        self.assertEqual([row["id"] for row in response.data], [self.pending.id])

        response = self.client.get(url, {"datasource": self.ds2.id})
        self.assertEqual([row["id"] for row in response.data], [self.pending.id])

        response = self.client.get(url, {"source": "bogus"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_outsider_gets_404(self):
        outsider = User.objects.create_user(username="qoutsider", email="qo@example.com", password="pw123456789")
        self.auth_as(outsider)
        for path in ("quality", "relations"):
            response = self.client.get(f"/api/v1/projects/{self.project.id}/{path}/")
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, path)


class SqlServerTypeTests(SimpleTestCase):
    """SQL Server specifics found by running the catalogue against
    AdventureWorks (docs/DEMO.md): CLR types, collations, binary samples."""

    def test_clr_types_are_registered_for_reflection(self):
        from sqlalchemy.dialects.mssql import base as mssql_base

        from .mssql_types import Geography, Geometry, HierarchyId

        self.assertIs(mssql_base.ischema_names["geography"], Geography)
        self.assertIs(mssql_base.ischema_names["geometry"], Geometry)
        self.assertIs(mssql_base.ischema_names["hierarchyid"], HierarchyId)

    def test_spatial_columns_are_never_aggregated_hierarchyid_is(self):
        # COUNT(geography) is refused by SQL Server, and one refused aggregate
        # failed the whole table's profiling (Person.Address).
        from .mssql_types import Geography, Geometry, HierarchyId

        for spatial in (Geography(), Geometry()):
            self.assertTrue(_skips_distinct(spatial, "mssql"))
            self.assertTrue(_skips_min_max(spatial, "mssql"))
        self.assertFalse(_skips_distinct(HierarchyId(), "mssql"))
        self.assertFalse(_skips_min_max(HierarchyId(), "mssql"))

    def test_an_unreflected_type_only_gets_a_null_count(self):
        import sqlalchemy

        for dialect in ("mssql", "postgresql"):
            self.assertTrue(_skips_distinct(sqlalchemy.types.NullType(), dialect))
            self.assertTrue(_skips_min_max(sqlalchemy.types.NullType(), dialect))

    def test_clr_values_are_selected_as_text_through_the_profiling_alias(self):
        import sqlalchemy

        from .mssql_types import Geography, HierarchyId

        table = sqlalchemy.Table(
            "Address",
            sqlalchemy.MetaData(),
            sqlalchemy.Column("SpatialLocation", Geography()),
            sqlalchemy.Column("OrganizationNode", HierarchyId()),
            schema="Person",
        ).alias("profiled")
        sample = str(sqlalchemy.select(table).compile(dialect=mssql.dialect()))
        # A method call needs at most a three-part name: `Person.Address.
        # SpatialLocation.STAsText()` is read as a remote function reference.
        self.assertIn("profiled.[SpatialLocation].STAsText() AS [SpatialLocation]", sample)
        self.assertIn("CAST(profiled.[OrganizationNode] AS NVARCHAR(4000)) AS [OrganizationNode]", sample)
        minimum = sqlalchemy.select(sqlalchemy.func.min(table.c.OrganizationNode).label("m"))
        self.assertIn("CAST(min(profiled.[OrganizationNode]) AS NVARCHAR(4000))", str(minimum.compile(dialect=mssql.dialect())))

    def test_type_label_uses_the_source_dialect_without_collation(self):
        import sqlalchemy

        from .introspection import _type_label
        from .mssql_types import Geography

        dialect = mssql.dialect()
        self.assertEqual(
            _type_label(sqlalchemy.NVARCHAR(50, collation="SQL_Latin1_General_CP1_CI_AS"), dialect), "NVARCHAR(50)"
        )
        self.assertEqual(_type_label(sqlalchemy.NVARCHAR(), dialect), "NVARCHAR(max)")
        self.assertEqual(_type_label(Geography(), dialect), "GEOGRAPHY")
        self.assertEqual(_type_label(sqlalchemy.types.NullType(), dialect), "NULL")
        column_type = sqlalchemy.NVARCHAR(50, collation="SQL_Latin1_General_CP1_CI_AS")
        _type_label(column_type, dialect)
        self.assertEqual(column_type.collation, "SQL_Latin1_General_CP1_CI_AS")  # the reflected type is untouched

    def test_long_binary_values_are_truncated_with_their_size(self):
        from .profiling import BINARY_VALUE_MAX_BYTES

        photo = b"GIF89a" + b"\x00" * 5000
        stored = _to_jsonable(photo)
        self.assertTrue(stored.startswith(photo[:BINARY_VALUE_MAX_BYTES].hex()))
        self.assertTrue(stored.endswith(f"… ({len(photo)} bytes)"))
        self.assertLess(len(stored), 100)
        self.assertEqual(_to_jsonable(b"\x01" * BINARY_VALUE_MAX_BYTES), "01" * BINARY_VALUE_MAX_BYTES)
