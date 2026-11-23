"""A saved SQL datasource can't point at the platform's own network
(docs/SECURITY_REVIEW.md, finding on SSRF through saved datasources).

The ad hoc connection test already refused private hosts; a datasource saved
with `host=postgres` (this app's own database) or `169.254.169.254` was not,
and every later connection test, preview and profiling run then connected
there with the stored secret.
"""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import DataSource, DBType

PUBLIC = [(2, 1, 6, "", ("93.184.215.14", 5432))]


def _resolving_to(address):
    return [(2, 1, 6, "", (address, 5432))]


class SavedDatasourceHostGuardTests(APITestCase):
    def setUp(self):
        self.pg_type = DBType.objects.get(code="postgresql")
        org = Organization.objects.create(name="Host Guard", slug="host-guard")
        self.owner = User.objects.create_user(username="hgowner", email="hg@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(organization=org, name="P", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        self.client.force_authenticate(self.owner)

    def create(self, host):
        return self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {
                "name": "ds",
                "db_type_id": self.pg_type.id,
                "host": host,
                "port": 5432,
                "database_name": "db",
                "username": "u",
                "password": "p",
            },
            format="json",
        )

    def test_private_loopback_and_metadata_addresses_are_refused_on_create(self):
        for address in ("10.0.0.5", "172.18.0.2", "127.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
            with self.subTest(address), patch(
                "apps.datasources.net_guard.socket.getaddrinfo", return_value=_resolving_to(address)
            ):
                response = self.create("internal.example.com")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("private or reserved address", str(response.data))
        self.assertFalse(DataSource.objects.exists())

    def test_a_name_with_one_private_record_is_refused(self):
        with patch(
            "apps.datasources.net_guard.socket.getaddrinfo",
            return_value=PUBLIC + _resolving_to("192.168.1.10"),
        ):
            self.assertEqual(self.create("mixed.example.com").status_code, status.HTTP_400_BAD_REQUEST)

    def test_public_host_is_accepted(self):
        with patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=PUBLIC):
            self.assertEqual(self.create("db.example.com").status_code, status.HTTP_201_CREATED)

    @override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="adventureworks")
    def test_allowlisted_on_premises_host_is_accepted(self):
        with patch("apps.datasources.net_guard.socket.getaddrinfo") as resolve:
            self.assertEqual(self.create("adventureworks").status_code, status.HTTP_201_CREATED)
        resolve.assert_not_called()

    def test_changing_the_host_is_checked_too(self):
        datasource = DataSource.objects.create(
            project=self.project, db_type=self.pg_type, name="ds", host="db.example.com", port=5432,
            database_name="db", username="u", password_encrypted="p", created_by=self.owner,
        )
        with patch("apps.datasources.net_guard.socket.getaddrinfo", return_value=_resolving_to("10.1.2.3")):
            response = self.client.patch(f"/api/v1/datasources/{datasource.id}/", {"host": "postgres"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        datasource.refresh_from_db()
        self.assertEqual(datasource.host, "db.example.com")

    def test_renaming_does_not_resolve_the_host(self):
        datasource = DataSource.objects.create(
            project=self.project, db_type=self.pg_type, name="ds", host="onprem.lan", port=5432,
            database_name="db", username="u", password_encrypted="p", created_by=self.owner,
        )
        with patch("apps.datasources.net_guard.socket.getaddrinfo") as resolve:
            response = self.client.patch(f"/api/v1/datasources/{datasource.id}/", {"name": "renamed"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        resolve.assert_not_called()
