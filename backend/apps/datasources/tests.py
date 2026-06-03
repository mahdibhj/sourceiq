import datetime
import decimal
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from apps.catalog.connections import resolve_schema
from apps.catalog.introspection import get_schema_preview

from .connectors import (
    MssqlConnector,
    PostgresConnector,
    SqlConnector,
    UnsafeQueryError,
    _json_safe,
    build_select_top_n,
    get_connector,
    run_read_only_query,
    validate_read_only_select,
)
from .connectors import test_connection as check_connection
from .models import DataSource, DBType

# Shapes socket.getaddrinfo returns: (family, type, proto, canonname, sockaddr).
# Patching resolution is how the ad hoc connection test's host guard is
# exercised without depending on real DNS.
PUBLIC_RESOLUTION = [(2, 1, 6, "", ("93.184.216.34", 5432))]
PRIVATE_RESOLUTION = [(2, 1, 6, "", ("10.0.0.5", 5432))]
LOOPBACK_RESOLUTION = [(2, 1, 6, "", ("127.0.0.1", 5432))]


class ValidateReadOnlySelectTests(SimpleTestCase):
    """SQL_DEV.md §4's preview guardrail — no DB/network involved."""

    def assert_allowed(self, sql):
        validate_read_only_select(sql)  # raises on failure

    def assert_rejected(self, sql):
        with self.assertRaises(UnsafeQueryError):
            validate_read_only_select(sql)

    def test_plain_select_allowed(self):
        self.assert_allowed("SELECT 1")

    def test_select_with_trailing_semicolon_and_whitespace_allowed(self):
        self.assert_allowed("  SELECT * FROM orders;  ")

    def test_cte_allowed(self):
        self.assert_allowed("WITH t AS (SELECT 1 AS x) SELECT * FROM t")

    def test_multiple_statements_rejected(self):
        self.assert_rejected("SELECT * FROM orders; DROP TABLE orders;")

    def test_insert_rejected(self):
        self.assert_rejected("INSERT INTO orders VALUES (1)")

    def test_update_rejected(self):
        self.assert_rejected("UPDATE orders SET x = 1")

    def test_delete_rejected(self):
        self.assert_rejected("DELETE FROM orders")

    def test_drop_rejected(self):
        self.assert_rejected("DROP TABLE orders")

    def test_select_into_rejected(self):
        self.assert_rejected("SELECT * INTO new_table FROM orders")

    def test_data_modifying_cte_rejected(self):
        self.assert_rejected("WITH t AS (INSERT INTO orders(x) VALUES (1) RETURNING id) SELECT * FROM t")

    def test_empty_sql_rejected(self):
        self.assert_rejected("   ")


class JsonSafeTests(SimpleTestCase):
    """Regression guard for _json_safe beyond bytes/bytearray: a
    datetime/date/time or decimal.Decimal cell value (e.g. from MSSQL) must
    not make a *successful* run_read_only_query result un-JSON-serializable,
    which for Agents Studio's Execute Query would turn real, successful query
    results into a cached "not JSON serializable" error. Asserts both the
    conversion itself and that the result actually round-trips through
    json.dumps."""

    def test_bytes_still_hex_encoded(self):
        self.assertEqual(_json_safe(b"\x01\x02"), "0102")

    def test_datetime_isoformat(self):
        value = datetime.datetime(2026, 7, 22, 14, 30, 0)
        self.assertEqual(_json_safe(value), "2026-07-22T14:30:00")

    def test_date_isoformat(self):
        self.assertEqual(_json_safe(datetime.date(2026, 7, 22)), "2026-07-22")

    def test_time_isoformat(self):
        self.assertEqual(_json_safe(datetime.time(14, 30, 0)), "14:30:00")

    def test_decimal_stringified_not_floated(self):
        # A string, not float() — a money/decimal column's exact value
        # shouldn't silently lose precision.
        self.assertEqual(_json_safe(decimal.Decimal("1234.5678")), "1234.5678")

    def test_uuid_stringified(self):
        # pymssql returns UNIQUEIDENTIFIER as uuid.UUID (AdventureWorks'
        # `rowguid` on every table); a plain JSONField refused it, so a failed
        # quality rule on such a column stored an error instead of its samples.
        import uuid

        value = uuid.UUID("9aadcb0d-36cf-483f-84d8-585c2d4ec6e9")
        self.assertEqual(_json_safe(value), "9aadcb0d-36cf-483f-84d8-585c2d4ec6e9")
        json.dumps([_json_safe(value)])

    def test_other_types_pass_through_unchanged(self):
        self.assertEqual(_json_safe("text"), "text")
        self.assertEqual(_json_safe(42), 42)
        self.assertIsNone(_json_safe(None))

    def test_a_row_of_mixed_types_actually_round_trips_through_json(self):
        row = [
            datetime.datetime(2026, 7, 22, 14, 30, 0),
            decimal.Decimal("99.95"),
            b"\xff",
            "orders",
            None,
        ]
        safe_row = [_json_safe(v) for v in row]
        # The real failure mode this fixes: json.dumps used to raise
        # TypeError on the raw datetime/Decimal values.
        json.dumps(safe_row)


def _unsaved_datasource(code, schema_name=None):
    """A DataSource that never touches the database — the registry only reads
    `db_type.code`/`name` and `schema_name`."""
    return DataSource(db_type=DBType(name=code.upper(), code=code), schema_name=schema_name)


class ConnectorRegistryTests(SimpleTestCase):
    """API_DATASOURCES.md — every per-type branch now lives behind
    `get_connector`; these pin that the move changed no behaviour."""

    def test_known_codes_get_their_connector(self):
        self.assertIsInstance(get_connector(_unsaved_datasource("postgresql")), PostgresConnector)
        self.assertIsInstance(get_connector(_unsaved_datasource("mssql")), MssqlConnector)

    def test_unknown_code_falls_back_to_the_generic_sql_connector(self):
        connector = get_connector(_unsaved_datasource("oracle"))
        self.assertIs(type(connector), SqlConnector)

    def test_dialect_comes_from_the_db_type(self):
        dialect = get_connector(_unsaved_datasource("mssql")).dialect
        self.assertEqual((dialect.code, dialect.label), ("mssql", "MSSQL"))

    def test_default_schema_per_type(self):
        self.assertEqual(resolve_schema(_unsaved_datasource("postgresql")), "public")
        self.assertEqual(resolve_schema(_unsaved_datasource("mssql")), "dbo")
        self.assertIsNone(resolve_schema(_unsaved_datasource("oracle")))

    def test_explicit_schema_wins_over_the_default(self):
        self.assertEqual(resolve_schema(_unsaved_datasource("mssql", schema_name="sales")), "sales")

    def test_unsupported_type_is_reported_not_attempted(self):
        datasource = _unsaved_datasource("oracle")
        self.assertEqual(check_connection(datasource), (False, "Unsupported database type: oracle"))
        with self.assertRaisesMessage(UnsafeQueryError, "Unsupported database type: oracle"):
            run_read_only_query(datasource, "SELECT 1")
        with self.assertRaisesMessage(UnsafeQueryError, "Unsupported database type: oracle"):
            build_select_top_n(datasource, "s", "t", 10)

    def test_unsafe_sql_is_rejected_before_the_type_is_even_checked(self):
        # Same order as before the registry: the guardrail's message wins.
        with self.assertRaisesMessage(UnsafeQueryError, "Only a SELECT statement"):
            run_read_only_query(_unsaved_datasource("oracle"), "DELETE FROM t")

    def test_top_n_is_dialect_correct_and_escaped(self):
        self.assertEqual(
            build_select_top_n(_unsaved_datasource("postgresql"), 'we"ird', "orders", 100),
            'SELECT * FROM "we""ird"."orders" LIMIT 100',
        )
        self.assertEqual(
            build_select_top_n(_unsaved_datasource("mssql"), "dbo", "or]ders", 100),
            "SELECT TOP 100 * FROM [dbo].[or]]ders]",
        )

    def test_the_guardrail_wraps_every_connector_execution(self):
        # The base class validates and JSON-coerces around `_execute_read_only`,
        # so a connector can't skip either by forgetting to call them.
        with patch.object(PostgresConnector, "_execute_read_only") as mock_execute:
            mock_execute.return_value = {
                "columns": ["at"],
                "rows": [[datetime.date(2026, 9, 18)]],
                "row_count": 1,
                "truncated": False,
            }
            result = run_read_only_query(_unsaved_datasource("postgresql"), "SELECT at FROM t")
            self.assertEqual(result["rows"], [["2026-09-18"]])

            with self.assertRaises(UnsafeQueryError):
                run_read_only_query(_unsaved_datasource("postgresql"), "DROP TABLE t")
            mock_execute.assert_called_once()

    @patch("apps.catalog.introspection.sql_schema_preview")
    def test_catalog_entry_points_dispatch_through_the_connector(self, mock_preview):
        mock_preview.return_value = [{"schema_name": "public", "tables": ["orders"]}]
        datasource = _unsaved_datasource("postgresql")
        self.assertEqual(get_schema_preview(datasource), mock_preview.return_value)
        mock_preview.assert_called_once_with(datasource)


# These tests are about permissions and serialization, not the host guard
# (test_host_guard.py): their placeholder hosts are declared allowed.
@override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="postgres,postgres-new,db.example.com,db2.example.com,evil.example.com")
class DataSourceTests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_list_db_types(self):
        self.auth_as(self.owner)
        response = self.client.get("/api/v1/db-types/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # PostgreSQL and MSSQL, plus REST and OData since the API form exists
        # (migration 0011, API_DATASOURCES.md step 9).
        self.assertEqual(response.data["count"], 4)
        kinds = {t["code"]: t["kind"] for t in response.data["results"]}
        self.assertEqual(kinds, {"postgresql": "sql", "mssql": "sql", "rest_api": "api", "odata": "api"})

    def test_owner_can_create_datasource(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {
                "name": "Main DB",
                "db_type_id": self.pg_type.id,
                "host": "postgres",
                "port": 5432,
                "database_name": "appdb",
                "username": "postgres",
                "password": "secret",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("password", response.data)
        self.assertEqual(response.data["connection_status"], "untested")

        datasource = DataSource.objects.get(name="Main DB")
        self.assertEqual(datasource.password_encrypted, "secret")

    def test_viewer_cannot_create_datasource(self):
        self.auth_as(self.viewer)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {
                "name": "Main DB",
                "db_type_id": self.pg_type.id,
                "host": "postgres",
                "port": 5432,
                "database_name": "appdb",
                "username": "postgres",
                "password": "secret",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_viewer_can_list_datasources(self):
        DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="Main DB",
            host="postgres",
            port=5432,
            database_name="appdb",
            username="postgres",
            password_encrypted="secret",
            created_by=self.owner,
        )
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/datasources/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_password_optional_on_update_and_kept_if_blank(self):
        datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="Main DB",
            host="postgres",
            port=5432,
            database_name="appdb",
            username="postgres",
            password_encrypted="original-secret",
            created_by=self.owner,
        )
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/datasources/{datasource.id}/", {"host": "postgres-new"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        datasource.refresh_from_db()
        self.assertEqual(datasource.host, "postgres-new")
        self.assertEqual(datasource.password_encrypted, "original-secret")

    @patch("apps.datasources.views.test_connection")
    def test_test_connection_action_updates_status(self, mock_test_connection):
        mock_test_connection.return_value = (True, "")
        datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="Main DB",
            host="postgres",
            port=5432,
            database_name="appdb",
            username="postgres",
            password_encrypted="secret",
            created_by=self.owner,
        )
        self.auth_as(self.owner)
        response = self.client.post(f"/api/v1/datasources/{datasource.id}/test-connection/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["ok"])
        datasource.refresh_from_db()
        self.assertEqual(datasource.connection_status, "ok")

    @patch("apps.datasources.views.test_connection")
    def test_test_connection_action_reports_failure(self, mock_test_connection):
        mock_test_connection.return_value = (False, "connection refused")
        datasource = DataSource.objects.create(
            project=self.project,
            db_type=self.pg_type,
            name="Main DB",
            host="postgres",
            port=5432,
            database_name="appdb",
            username="postgres",
            password_encrypted="secret",
            created_by=self.owner,
        )
        self.auth_as(self.owner)
        response = self.client.post(f"/api/v1/datasources/{datasource.id}/test-connection/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["ok"])
        datasource.refresh_from_db()
        self.assertEqual(datasource.connection_status, "failed")

    def adhoc_payload(self, **overrides):
        payload = {
            "project": self.project.id,
            "db_type_id": self.pg_type.id,
            "host": "db.example.com",
            "port": 5432,
            "database_name": "appdb",
            "username": "postgres",
            "password": "secret",
        }
        payload.update(overrides)
        return payload

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_adhoc_test_connection_does_not_require_a_saved_datasource(self, mock_test_connection, _resolve):
        mock_test_connection.return_value = (True, "")
        self.auth_as(self.owner)
        response = self.client.post("/api/v1/datasources/test-connection/", self.adhoc_payload())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["ok"])
        self.assertEqual(DataSource.objects.count(), 0)


class AdHocConnectionTestGuardTests(APITestCase):
    """The four bounds put on `/datasources/test-connection/` by
    docs/SECURITY_REVIEW.md C-04 — the endpoint connects to a host the caller
    chooses and persists nothing, so it was a port scanner with an audit trail
    of exactly zero rows."""

    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.outsider = User.objects.create_user(
            username="outsider", email="outsider@example.com", password="pw123456789"
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def payload(self, **overrides):
        data = {
            "project": self.project.id,
            "db_type_id": self.pg_type.id,
            "host": "db.example.com",
            "port": 5432,
            "database_name": "appdb",
            "username": "postgres",
            "password": "secret",
        }
        data.update(overrides)
        return data

    def post(self, **overrides):
        return self.client.post("/api/v1/datasources/test-connection/", self.payload(**overrides))

    # --- 1. host guard ----------------------------------------------------

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PRIVATE_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_private_address_is_refused_without_connecting(self, mock_test_connection, _resolve):
        self.auth_as(self.owner)
        response = self.post(host="internal.acme.lan")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["ok"])
        self.assertIn("private", response.data["message"])
        # The point of the check: no outbound connection is even attempted, so
        # nothing can be learned from timing either.
        mock_test_connection.assert_not_called()

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=LOOPBACK_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_loopback_is_refused(self, mock_test_connection, _resolve):
        self.auth_as(self.owner)
        response = self.post(host="localhost", port=6379)
        self.assertFalse(response.data["ok"])
        mock_test_connection.assert_not_called()

    @override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="onprem.acme.lan")
    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PRIVATE_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_allowlisted_private_host_goes_through(self, mock_test_connection, _resolve):
        # An on-premises database is a real case; it is named one host at a
        # time rather than reopening the whole private range.
        mock_test_connection.return_value = (True, "")
        self.auth_as(self.owner)
        response = self.post(host="onprem.acme.lan")
        self.assertTrue(response.data["ok"])
        mock_test_connection.assert_called_once()

    # --- 2. management role ------------------------------------------------

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_viewer_is_refused(self, mock_test_connection, _resolve):
        self.auth_as(self.viewer)
        response = self.post()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        mock_test_connection.assert_not_called()

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_member_of_another_organization_gets_a_404(self, mock_test_connection, _resolve):
        # 404, not 403 — the existence of another organization's project is
        # not something this endpoint confirms.
        self.auth_as(self.outsider)
        response = self.post()
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        mock_test_connection.assert_not_called()

    @patch("apps.datasources.views.test_connection")
    def test_missing_project_is_a_404(self, mock_test_connection):
        self.auth_as(self.owner)
        response = self.client.post(
            "/api/v1/datasources/test-connection/",
            {
                "db_type_id": self.pg_type.id,
                "host": "db.example.com",
                "port": 5432,
                "database_name": "appdb",
                "username": "postgres",
                "password": "secret",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        mock_test_connection.assert_not_called()

    def test_anonymous_caller_is_refused(self):
        response = self.client.post("/api/v1/datasources/test-connection/", self.payload())
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # --- 3. generic failure message ----------------------------------------

    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_driver_error_text_is_not_returned_to_the_caller(self, mock_test_connection, _resolve):
        mock_test_connection.return_value = (
            False,
            'FATAL: password authentication failed for user "postgres" (PostgreSQL 16.2 on db-prod-3)',
        )
        self.auth_as(self.owner)
        response = self.post()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["ok"])
        # Versions, hostnames and topology are exactly what turns a failed
        # test into a scan result.
        self.assertNotIn("PostgreSQL 16.2", response.data["message"])
        self.assertNotIn("db-prod-3", response.data["message"])

    # --- 4. throttle --------------------------------------------------------

    @override_settings(
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "connection-test-throttle",
            }
        }
    )
    @patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC_RESOLUTION)
    @patch("apps.datasources.views.test_connection")
    def test_attempts_are_rate_limited(self, mock_test_connection, _resolve):
        mock_test_connection.return_value = (True, "")
        cache.clear()
        self.auth_as(self.owner)
        for _ in range(10):
            self.assertEqual(self.post().status_code, status.HTTP_200_OK)

        self.assertEqual(self.post().status_code, status.HTTP_429_TOO_MANY_REQUESTS)
