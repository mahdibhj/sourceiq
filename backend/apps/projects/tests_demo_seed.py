"""`manage.py seed_demo` (apps/projects/demo_seed.py, docs/DEMO.md).

The source side is faked: the real run against the AdventureWorks container
is the demo itself. What is tested here is what the command owns — the
production guard, the objects it creates, and that a second run creates
nothing new.
"""

import io
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from apps.catalog.models import DsColumn, DsTable, QualityRule
from apps.datasources.models import DataSource
from apps.organizations.models import Organization, OrganizationMembership
from apps.sqldev.models import QueryExec

from .demo_seed import QUALITY_RULES
from .models import Project, UserProjectRole


class FakeConnector:
    """Introspection creates exactly the tables and columns the example rules
    target, so the rule step has something to attach to."""

    def __init__(self, datasource):
        self.datasource = datasource

    def test_connection(self):
        return True, ""

    def list_objects(self):
        return []

    def introspect(self, tables=None):
        for schema, table_name, column_name, *_ in QUALITY_RULES:
            ds_table, _ = DsTable.objects.get_or_create(
                datasource=self.datasource, schema_name=schema, table_name=table_name
            )
            if column_name:
                DsColumn.objects.get_or_create(
                    ds_table=ds_table, name=column_name, defaults={"data_type": "INTEGER"}
                )

    def profile_table(self, ds_table):
        ds_table.row_count = 10
        ds_table.save(update_fields=["row_count"])


def fake_preview(query_exec):
    query_exec.preview_sample = {"columns": ["x"], "rows": [[1]], "row_count": 1, "truncated": False}
    query_exec.execution_log = ""
    query_exec.last_previewed_sql = query_exec.source_sql
    query_exec.status = QueryExec.Status.GENERATED
    query_exec.save()


@patch.dict(
    os.environ,
    {
        "DEMO_MSSQL_READER_PASSWORD": "Reader-pass-1",
        "ENVIRONMENT": "development",
        # Whatever the developer's own .env says, the defaults are under test.
        "DEMO_USER_USERNAME": "",
        "DEMO_USER_PASSWORD": "",
        "DEMO_MSSQL_HOST": "",
    },
)
@patch("apps.projects.demo_seed.run_preview", side_effect=fake_preview)
@patch("apps.projects.demo_seed.run_datasource_checks", return_value={"rules": 7, "passed": 6, "failed": 1})
@patch(
    "apps.projects.demo_seed.scan_datasource_routines",
    return_value=SimpleNamespace(status="success", error="", routine_count=0),
)
@patch("apps.projects.demo_seed.get_connector", side_effect=FakeConnector)
@override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="adventureworks")
class SeedDemoTests(TestCase):
    def run_seed(self, *args):
        out = io.StringIO()
        call_command("seed_demo", *args, stdout=out)
        return out.getvalue()

    def test_builds_the_demo_workspace(self, *mocks):
        output = self.run_seed()

        user = User.objects.get(username="demo")
        organization = Organization.objects.get(slug="sourceiq-demo")
        self.assertTrue(
            OrganizationMembership.objects.filter(
                user=user, organization=organization, role=OrganizationMembership.Role.OWNER
            ).exists()
        )
        project = Project.objects.get(organization=organization, name="AdventureWorks demo")
        self.assertTrue(UserProjectRole.objects.filter(user=user, project=project, role="owner").exists())

        datasource = DataSource.objects.get(project=project)
        self.assertEqual(datasource.db_type.code, "mssql")
        self.assertEqual((datasource.host, datasource.port), ("adventureworks", 1433))
        self.assertEqual((datasource.database_name, datasource.username), ("AdventureWorks2022", "sourceiq_reader"))
        self.assertEqual(datasource.password_encrypted, "Reader-pass-1")
        self.assertEqual(datasource.connection_status, DataSource.ConnectionStatus.OK)

        self.assertEqual(QualityRule.objects.filter(ds_table__datasource=datasource).count(), len(QUALITY_RULES))
        worksheets = QueryExec.objects.filter(datasource=datasource)
        self.assertEqual(worksheets.count(), 2)
        self.assertEqual(set(worksheets.values_list("status", flat=True)), {QueryExec.Status.FINAL})

        # A generated password is printed once, and it is the real one.
        self.assertIn("generated now and shown only once", output)
        password = output.split("with password: ")[1].split()[0]
        self.assertTrue(user.check_password(password))

    def test_a_second_run_creates_nothing_new(self, *mocks):
        self.run_seed()
        password_hash = User.objects.get(username="demo").password
        output = self.run_seed()

        self.assertEqual(User.objects.filter(username="demo").count(), 1)
        self.assertEqual(User.objects.get(username="demo").password, password_hash)
        self.assertNotIn("shown only once", output)
        self.assertEqual(Project.objects.filter(name="AdventureWorks demo").count(), 1)
        self.assertEqual(DataSource.objects.count(), 1)
        self.assertEqual(QualityRule.objects.count(), len(QUALITY_RULES))
        self.assertEqual(QueryExec.objects.count(), 2)

    def test_the_demo_password_can_come_from_the_environment(self, *mocks):
        with patch.dict(os.environ, {"DEMO_USER_PASSWORD": "Chosen-demo-pass-1"}):
            output = self.run_seed()
        self.assertTrue(User.objects.get(username="demo").check_password("Chosen-demo-pass-1"))
        self.assertNotIn("Chosen-demo-pass-1", output)

    def test_refuses_to_run_in_production_without_force(self, *mocks):
        with patch.dict(os.environ, {"ENVIRONMENT": "production"}):
            with self.assertRaisesMessage(CommandError, "production"):
                self.run_seed()
            self.assertFalse(User.objects.filter(username="demo").exists())
            self.run_seed("--force")
        self.assertTrue(User.objects.filter(username="demo").exists())

    def test_requires_the_reader_password(self, *mocks):
        with patch.dict(os.environ, {"DEMO_MSSQL_READER_PASSWORD": ""}):
            with self.assertRaisesMessage(CommandError, "DEMO_MSSQL_READER_PASSWORD"):
                self.run_seed()

    def test_a_connection_failure_stops_the_seed_with_a_hint(self, mock_get_connector, *mocks):
        class Unreachable(FakeConnector):
            def test_connection(self):
                return False, "Adaptive Server is unavailable"

        mock_get_connector.side_effect = Unreachable
        with self.assertRaisesMessage(CommandError, "profile demo"):
            self.run_seed()
        self.assertEqual(DataSource.objects.get().connection_status, DataSource.ConnectionStatus.FAILED)

    def test_a_table_that_fails_to_profile_is_tried_once_more(self, mock_get_connector, *mocks):
        attempts = {}

        class ColdServer(FakeConnector):
            """Every table times out on its first scan; Person.Person never recovers."""

            def profile_table(self, ds_table):
                key = f"{ds_table.schema_name}.{ds_table.table_name}"
                attempts[key] = attempts.get(key, 0) + 1
                if attempts[key] == 1 or key == "Person.Person":
                    raise RuntimeError("connection timed out\n[SQL: SELECT count(*) FROM a_very_long_statement]")
                super().profile_table(ds_table)

        mock_get_connector.side_effect = ColdServer
        output = self.run_seed()

        self.assertTrue(attempts)
        self.assertEqual(set(attempts.values()), {2})
        self.assertIn("(1 failed)", output)
        self.assertIn("Person.Person: connection timed out", output)
        self.assertNotIn("a_very_long_statement", output)

    def test_the_demo_host_must_be_declared_like_any_private_host(self, *mocks):
        # The seed writes through the ORM, not the API serializer: it applies
        # the private-host guard itself instead of being the way around it.
        with self.settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS=""):
            with self.assertRaisesMessage(CommandError, "DATASOURCES_ALLOWED_PRIVATE_HOSTS=adventureworks"):
                self.run_seed()
        self.assertFalse(DataSource.objects.exists())
        self.assertFalse(User.objects.filter(username="demo").exists())
