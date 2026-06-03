"""API datasources, step 2 (API_DATASOURCES.md): the data model, what a
valid configuration is, and the datasource/endpoint API around them. No
network here — connecting to an API is step 3."""

from django.contrib.auth.models import User
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsTable
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .api import config
from .connectors import Connector, get_connector
from .models import ApiConnection, ApiEndpoint, ApiTableBinding, DataSource, DBType

PASSWORD = "pw123456789"
CA_PEM = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"


class ApiConfigValidationTests(SimpleTestCase):
    """`api/config.py` — the one definition of a well-formed configuration."""

    def test_base_url_must_be_https(self):
        self.assertEqual(config.validate_base_url("https://api.example.com/v1"), [])
        self.assertTrue(config.validate_base_url("http://api.example.com"))
        self.assertTrue(config.validate_base_url("api.example.com"))

    def test_plain_http_only_for_an_allow_listed_private_host(self):
        self.assertEqual(config.validate_base_url("http://sap-b1.local:50000", {"sap-b1.local"}), [])

    def test_credentials_in_the_base_url_are_refused(self):
        self.assertTrue(config.validate_base_url("https://user:pw@api.example.com"))

    def test_paths_cannot_leave_the_base_url(self):
        self.assertEqual(config.validate_relative_path("/v1/orders"), [])
        self.assertEqual(config.validate_relative_path("BusinessPartners"), [])
        self.assertTrue(config.validate_relative_path("https://evil.example.com/x"))
        self.assertTrue(config.validate_relative_path("//evil.example.com/x"))

    def test_path_parameters_are_not_supported_yet(self):
        self.assertTrue(config.validate_relative_path("/orders/{id}"))

    def test_credential_headers_are_refused_in_plain_headers(self):
        self.assertEqual(config.validate_headers({"Accept": "application/json"}), [])
        self.assertTrue(config.validate_headers({"authorization": "Bearer x"}))
        self.assertTrue(config.validate_headers({"Cookie": "B1SESSION=x"}))

    def test_a_secret_typed_into_the_clear_params_is_refused(self):
        self.assertTrue(config.validate_auth_params({"password": "hunter2"}))
        self.assertTrue(config.validate_auth_params({"Client_Secret": "x"}))
        self.assertEqual(config.validate_auth_params({"client_id": "abc", "token_url": "https://t"}), [])

    def test_each_auth_type_needs_its_params_and_a_secret(self):
        self.assertEqual(config.validate_auth("none", {}, has_secret=False), [])
        self.assertTrue(config.validate_auth("bearer", {}, has_secret=False))
        self.assertEqual(config.validate_auth("bearer", {}, has_secret=True), [])
        self.assertTrue(config.validate_auth("api_key", {"name": "X-Key"}, has_secret=True))
        self.assertTrue(config.validate_auth("api_key", {"name": "X-Key", "location": "body"}, has_secret=True))
        self.assertEqual(config.validate_auth("api_key", {"name": "X-Key", "location": "header"}, has_secret=True), [])

    def test_oauth_token_url_must_be_https(self):
        params = {"token_url": "http://login.example.com/token", "client_id": "abc"}
        self.assertTrue(config.validate_auth("oauth2_client_credentials", params, has_secret=True))

    def test_session_login_paths_are_relative(self):
        params = {"login_path": "https://evil.example.com/Login", "username": "manager"}
        self.assertTrue(config.validate_auth("session_login", params, has_secret=True))

    def test_pagination_rules(self):
        self.assertEqual(config.validate_pagination({"type": "none"}, is_odata=False), [])
        self.assertEqual(config.validate_pagination({"type": "odata"}, is_odata=True), [])
        self.assertTrue(config.validate_pagination({"type": "page"}, is_odata=True))
        self.assertTrue(config.validate_pagination({"type": "odata"}, is_odata=False))
        self.assertTrue(config.validate_pagination({"type": "page", "page_param": "p"}, is_odata=False))
        self.assertTrue(config.validate_pagination({"type": "page", "page_param": "p", "page_size": 0}, is_odata=False))
        self.assertTrue(config.validate_pagination({"type": "cursor", "cursor_param": "c", "cursor_path": "next", "x": 1}, is_odata=False))
        self.assertEqual(
            config.validate_pagination({"type": "page", "page_param": "p", "page_size": 100, "first_page": 0}, is_odata=False),
            [],
        )

    def test_ca_certificate_is_a_public_certificate(self):
        self.assertEqual(config.validate_ca_certificate(CA_PEM), [])
        self.assertTrue(config.validate_ca_certificate("-----BEGIN PRIVATE KEY-----\n..."))
        self.assertTrue(config.validate_ca_certificate("not a certificate"))


# These tests are about permissions and serialization, not the host guard
# (test_host_guard.py): their placeholder hosts are declared allowed.
@override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="postgres,postgres-new,db.example.com,db2.example.com,evil.example.com")
class ApiDatasourceApiTests(APITestCase):
    def setUp(self):
        # Seeded inactive until the API connectors exist (migration 0009);
        # these tests exercise the model and API that come before them.
        self.rest_type = DBType.objects.get(code="rest_api")
        self.odata_type = DBType.objects.get(code="odata")
        DBType.objects.filter(pk__in=[self.rest_type.pk, self.odata_type.pk]).update(is_active=True)
        self.pg_type = DBType.objects.get(code="postgresql")

        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        self.owner = self._member("owner", self.org, OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(organization=self.org, name="Warehouse", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        self.viewer = self._member("viewer", self.org, OrganizationMembership.Role.MEMBER)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.outsider_org = Organization.objects.create(name="Other Co", slug="other-co")
        self.outsider = self._member("outsider", self.outsider_org, OrganizationMembership.Role.OWNER)

    def _member(self, username, org, role):
        user = User.objects.create_user(username=username, email=f"{username}@example.com", password=PASSWORD)
        OrganizationMembership.objects.create(user=user, organization=org, role=role)
        return user

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": PASSWORD})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def assert_field_error(self, response, field):
        # config/exceptions.py flattens every error to {"detail": str, "code"}:
        # the field name is inside `detail`, which is what the frontend shows.
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn(field, str(response.data["detail"]))

    def create_api_datasource(self, db_type=None, **connection):
        payload = {
            "name": "Orders API",
            "db_type_id": (db_type or self.rest_type).id,
            "api_connection": {"base_url": "https://api.example.com/v1/", "auth_type": "none", **connection},
        }
        return self.client.post(f"/api/v1/projects/{self.project.id}/datasources/", payload, format="json")

    def make_datasource(self, db_type=None):
        datasource = DataSource.objects.create(
            project=self.project, db_type=db_type or self.rest_type, name="Orders API", created_by=self.owner
        )
        ApiConnection.objects.create(
            datasource=datasource,
            base_url="https://api.example.com",
            auth_type="bearer",
            auth_secret_encrypted="stored-token",
        )
        return datasource

    # --- datasource ---------------------------------------------------------

    def test_create_api_datasource_with_its_connection(self):
        self.auth_as(self.owner)
        response = self.create_api_datasource(auth_type="bearer", auth_secret="tok-123")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        connection = response.data["api_connection"]
        self.assertEqual(connection["base_url"], "https://api.example.com/v1")  # trailing slash dropped
        self.assertTrue(connection["has_auth_secret"])
        self.assertNotIn("auth_secret", connection)
        self.assertEqual(response.data["db_type"]["kind"], "api")

        datasource = DataSource.objects.get(pk=response.data["id"])
        self.assertEqual(datasource.api_connection.auth_secret_encrypted, "tok-123")
        self.assertEqual((datasource.host, datasource.port, datasource.password_encrypted), ("", None, ""))

    def test_api_datasource_needs_its_connection(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {"name": "Orders API", "db_type_id": self.rest_type.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "api_connection")

    def test_api_datasource_refuses_sql_fields(self):
        self.auth_as(self.owner)
        payload = {
            "name": "Orders API",
            "db_type_id": self.rest_type.id,
            "host": "db.example.com",
            "password": "secret",
            "api_connection": {"base_url": "https://api.example.com"},
        }
        response = self.client.post(f"/api/v1/projects/{self.project.id}/datasources/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "host")
        self.assert_field_error(response, "password")

    def test_plain_http_only_for_an_allow_listed_host(self):
        # The operator's allow-list reaches the serializer: an on-premise API
        # declared there may use plain http, anything else may not.
        self.auth_as(self.owner)
        with self.settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="sap-b1.local"):
            response = self.create_api_datasource(base_url="http://sap-b1.local:50000/b1s/v1")
            self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
            response = self.create_api_datasource(base_url="http://api.example.com")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_secret_is_required_for_an_authenticated_api(self):
        self.auth_as(self.owner)
        response = self.create_api_datasource(auth_type="bearer")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "api_connection")

    def test_credential_header_is_refused(self):
        self.auth_as(self.owner)
        response = self.create_api_datasource(default_headers={"Authorization": "Bearer leaked"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "default_headers")

    def test_health_path_is_rest_only(self):
        self.auth_as(self.owner)
        response = self.create_api_datasource(db_type=self.odata_type, health_path="/ping")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inactive_api_type_cannot_be_chosen(self):
        self.rest_type.is_active = False
        self.rest_type.save()
        self.auth_as(self.owner)
        response = self.create_api_datasource()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "db_type_id")

    def test_patching_only_the_secret_keeps_the_rest(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/datasources/{datasource.id}/", {"api_connection": {"auth_secret": "new-token"}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        datasource.api_connection.refresh_from_db()
        self.assertEqual(datasource.api_connection.auth_secret_encrypted, "new-token")
        self.assertEqual(datasource.api_connection.auth_type, "bearer")

    def test_blank_secret_on_update_keeps_the_stored_one(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/datasources/{datasource.id}/",
            {"api_connection": {"auth_secret": "", "default_headers": {"Accept": "application/json"}}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        datasource.api_connection.refresh_from_db()
        self.assertEqual(datasource.api_connection.auth_secret_encrypted, "stored-token")
        self.assertEqual(datasource.api_connection.default_headers, {"Accept": "application/json"})

    def test_a_patch_without_the_connection_leaves_it_alone(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.patch(f"/api/v1/datasources/{datasource.id}/", {"description": "Orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["api_connection"]["base_url"], "https://api.example.com")

    def test_cannot_switch_between_sql_and_api(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/datasources/{datasource.id}/", {"db_type_id": self.pg_type.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "db_type_id")

    def test_sql_datasource_still_requires_its_connection_fields(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {"name": "Main DB", "db_type_id": self.pg_type.id, "password": "secret"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        for field in ("host", "port", "database_name", "username"):
            self.assert_field_error(response, field)

    def test_sql_datasource_cannot_blank_a_connection_field(self):
        datasource = DataSource.objects.create(
            project=self.project, db_type=self.pg_type, name="Main DB", host="postgres", port=5432,
            database_name="appdb", username="postgres", password_encrypted="secret", created_by=self.owner,
        )
        self.auth_as(self.owner)
        response = self.client.patch(f"/api/v1/datasources/{datasource.id}/", {"host": ""}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "host")

    def test_sql_datasource_has_no_api_connection(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {
                "name": "Main DB", "db_type_id": self.pg_type.id, "host": "postgres", "port": 5432,
                "database_name": "appdb", "username": "postgres", "password": "secret",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertIsNone(response.data["api_connection"])

    def test_an_unknown_api_type_is_unsupported_not_sent_to_sqlalchemy(self):
        # REST and OData have connectors (step 3). Any other API code gets the
        # base Connector, never the SQL fallback with "http" as a driver.
        graphql = DBType.objects.create(name="GraphQL", code="graphql", kind="api", driver="http", default_port=443)
        datasource = self.make_datasource(graphql)
        self.assertIs(type(get_connector(datasource)), Connector)
        self.assertEqual(get_connector(datasource).test_connection(), (False, "Unsupported database type: graphql"))

    # --- endpoints ------------------------------------------------------------

    def endpoints_url(self, datasource):
        return f"/api/v1/datasources/{datasource.id}/endpoints/"

    def test_create_rest_endpoint_with_defaults(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.post(
            self.endpoints_url(datasource), {"name": "orders", "path": "/orders", "records_path": "data"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["group"], "api")
        self.assertEqual(response.data["pagination"], {"type": "none"})
        self.assertEqual(response.data["source"], "manual")
        self.assertEqual(response.data["tables"], [])

    def test_odata_endpoint_defaults_and_rules(self):
        datasource = self.make_datasource(self.odata_type)
        self.auth_as(self.owner)
        response = self.client.post(self.endpoints_url(datasource), {"name": "orders", "path": "Orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual((response.data["group"], response.data["pagination"]), ("odata", {"type": "odata"}))

        response = self.client.post(
            self.endpoints_url(datasource), {"name": "items", "path": "Items", "records_path": "value"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "records_path")

    def test_endpoint_rejects_an_absolute_path_and_bad_pagination(self):
        datasource = self.make_datasource()
        self.auth_as(self.owner)
        response = self.client.post(
            self.endpoints_url(datasource),
            {"name": "orders", "path": "https://evil.example.com/orders", "pagination": {"type": "page"}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "path")

        response = self.client.post(
            self.endpoints_url(datasource), {"name": "orders", "path": "/orders", "pagination": {"type": "page"}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "pagination")

    def test_endpoint_names_are_unique_per_datasource(self):
        datasource = self.make_datasource()
        ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        self.auth_as(self.owner)
        response = self.client.post(self.endpoints_url(datasource), {"name": "orders", "path": "/v2/orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "name")

    def test_no_endpoints_on_a_sql_datasource(self):
        datasource = DataSource.objects.create(
            project=self.project, db_type=self.pg_type, name="Main DB", host="postgres", port=5432,
            database_name="appdb", username="postgres", password_encrypted="secret", created_by=self.owner,
        )
        self.auth_as(self.owner)
        response = self.client.post(self.endpoints_url(datasource), {"name": "orders", "path": "/orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_viewer_reads_but_cannot_write_endpoints(self):
        datasource = self.make_datasource()
        ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        self.auth_as(self.viewer)
        self.assertEqual(len(self.client.get(self.endpoints_url(datasource)).data), 1)
        response = self.client.post(self.endpoints_url(datasource), {"name": "items", "path": "/items"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_another_organization_gets_a_404(self):
        datasource = self.make_datasource()
        endpoint = ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        self.auth_as(self.outsider)
        self.assertEqual(self.client.get(self.endpoints_url(datasource)).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.get(f"/api/v1/api-endpoints/{endpoint.id}/").status_code, status.HTTP_404_NOT_FOUND)

    def test_rename_is_blocked_once_tables_are_catalogued(self):
        datasource = self.make_datasource()
        endpoint = ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        table = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders")
        ApiTableBinding.objects.create(ds_table=table, endpoint=endpoint)
        self.auth_as(self.owner)

        response = self.client.patch(f"/api/v1/api-endpoints/{endpoint.id}/", {"name": "sales_orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assert_field_error(response, "name")

        response = self.client.patch(f"/api/v1/api-endpoints/{endpoint.id}/", {"path": "/v2/orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["tables"][0]["table_name"], "orders")

    def test_deleting_an_endpoint_keeps_its_catalogued_tables(self):
        datasource = self.make_datasource()
        endpoint = ApiEndpoint.objects.create(datasource=datasource, name="orders", path="/orders")
        table = DsTable.objects.create(datasource=datasource, schema_name="api", table_name="orders")
        ApiTableBinding.objects.create(ds_table=table, endpoint=endpoint)
        self.auth_as(self.owner)
        response = self.client.delete(f"/api/v1/api-endpoints/{endpoint.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(DsTable.objects.filter(pk=table.pk).exists())
        self.assertFalse(ApiTableBinding.objects.exists())



# These tests are about permissions and serialization, not the host guard
# (test_host_guard.py): their placeholder hosts are declared allowed.
@override_settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="postgres,postgres-new,db.example.com,db2.example.com,evil.example.com")
class ConnectionNeedsManageTests(APITestCase):
    """Replacing a secret — or changing where the platform connects, which
    would send the stored secret there — needs `manage` on Datasources, not
    `edit` (ROLES_AND_PERMISSIONS.md: "manage garde ce qui touche un
    secret"). Renaming, or setting the AI data exposure, stays an `edit`."""

    def setUp(self):
        from apps.authz.enums import Action, Module, Scope
        from apps.authz.models import RoleProfile

        self.rest_type = DBType.objects.get(code="rest_api")
        self.pg_type = DBType.objects.get(code="postgresql")
        org = Organization.objects.create(name="Acme", slug="acme")
        self.owner = User.objects.create_user(username="owner", password=PASSWORD)
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(organization=org, name="W", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

        # A member whose only reach into the project is a custom role with
        # `edit` but not `manage` on Datasources.
        self.editor = User.objects.create_user(username="editor", password=PASSWORD)
        membership = OrganizationMembership.objects.create(
            user=self.editor, organization=org, role=OrganizationMembership.Role.MEMBER
        )
        membership.role_profile = RoleProfile.objects.get(is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped")
        membership.save()
        profile = RoleProfile.objects.create(code="ds_editor", name="DS editor", scope=Scope.PROJECT, organization=org)
        profile.set_grid({Module.DATASOURCES: {Action.EDIT}})
        UserProjectRole.objects.create(
            user=self.editor, project=self.project, role=UserProjectRole.Role.VIEWER, role_profile=profile
        )

        self.sql = DataSource.objects.create(
            project=self.project, db_type=self.pg_type, name="Main DB", host="db.example.com", port=5432,
            database_name="appdb", username="reader", password_encrypted="secret", created_by=self.owner,
        )
        self.api = DataSource.objects.create(project=self.project, db_type=self.rest_type, name="Shop", created_by=self.owner)
        ApiConnection.objects.create(
            datasource=self.api, base_url="https://api.example.com/v1", auth_type="bearer",
            auth_secret_encrypted="tok", default_headers={"Accept": "application/json"},
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": PASSWORD})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def patch(self, datasource, body):
        return self.client.patch(f"/api/v1/datasources/{datasource.id}/", body, format="json")

    # --- what `edit` still does -------------------------------------------------------

    def test_editor_renames_even_when_the_form_echoes_the_connection(self):
        # The drawer sends the connection fields back unchanged; that isn't a change.
        self.auth_as(self.editor)
        response = self.patch(self.sql, {
            "name": "Main DB (prod)", "host": "db.example.com", "port": 5432, "database_name": "appdb",
            "username": "reader", "db_type_id": self.pg_type.id,
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        response = self.patch(self.api, {
            "name": "Shop API", "api_connection": {
                "base_url": "https://api.example.com/v1/", "auth_type": "bearer", "auth_params": {},
                "default_headers": {"Accept": "application/json"}, "ca_certificate": "", "health_path": "",
            },
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_editor_sets_the_ai_data_exposure(self):
        self.auth_as(self.editor)
        response = self.patch(self.sql, {"llm_data_exposure": "no_sample_rows"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    # --- what needs `manage` -------------------------------------------------------------

    def test_editor_cannot_replace_a_password_or_an_api_secret(self):
        self.auth_as(self.editor)
        self.assertEqual(self.patch(self.sql, {"password": "new"}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.patch(self.api, {"api_connection": {"auth_secret": "new"}}).status_code, status.HTTP_403_FORBIDDEN
        )
        self.api.api_connection.refresh_from_db()
        self.assertEqual(self.api.api_connection.auth_secret_encrypted, "tok")

    def test_editor_cannot_move_the_connection_elsewhere(self):
        # Pointing the stored secret at another host is as sensitive as the secret.
        self.auth_as(self.editor)
        self.assertEqual(self.patch(self.sql, {"host": "evil.example.com"}).status_code, status.HTTP_403_FORBIDDEN)
        response = self.patch(self.api, {"api_connection": {"base_url": "https://evil.example.com"}})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        response = self.patch(self.api, {"api_connection": {"default_headers": {"X-Forward-To": "evil"}}})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_editor_cannot_create_a_datasource(self):
        self.auth_as(self.editor)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/datasources/",
            {"name": "New", "db_type_id": self.rest_type.id, "api_connection": {"base_url": "https://api.example.com"}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_editor_still_lists_datasources(self):
        self.auth_as(self.editor)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/datasources/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_a_manager_changes_the_connection(self):
        self.auth_as(self.owner)
        self.assertEqual(self.patch(self.sql, {"host": "db2.example.com"}).status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.patch(self.api, {"api_connection": {"auth_secret": "rotated"}}).status_code, status.HTTP_200_OK
        )
