"""API datasources, step 6 (API_DATASOURCES.md): OpenAPI and
$metadata discovery, Try, and bulk creation of the proposals kept."""

import json

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .api.discovery import detect_records_path, load_spec
from .api.http import ApiRequestError
from .models import ApiConnection, ApiEndpoint, DataSource, DBType
from .test_api_http import ApiHttpTestMixin
from .test_api_introspection import V4_METADATA
from .test_api_preview import ORDERS

PASSWORD = "pw123456789"

SPEC = {
    "openapi": "3.0.3",
    "servers": [{"url": "https://api.example.com/v1/shop"}],
    "paths": {
        "/orders": {
            "get": {
                "summary": "List orders",
                "parameters": [{"name": "page", "in": "query"}, {"name": "per_page", "in": "query"}],
                "responses": {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/OrderList"}}}}},
            }
        },
        "/customers": {
            "get": {
                "parameters": [{"$ref": "#/components/parameters/Cursor"}],
                "responses": {
                    "200": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "allOf": [
                                        {"type": "object", "properties": {"data": {"type": "array", "items": {}}}},
                                        {"type": "object", "properties": {"next_cursor": {"type": "string"}}},
                                    ]
                                }
                            }
                        }
                    }
                },
            }
        },
        "/events": {
            "get": {
                "parameters": [{"name": "offset", "in": "query"}, {"name": "limit", "in": "query"}],
                "responses": {"200": {"content": {"application/json": {"schema": {"type": "object", "properties": {"meta": {"type": "object", "properties": {"items": {"type": "array", "items": {}}}}}}}}}},
            }
        },
        "/logs": {
            "get": {
                "responses": {"200": {"headers": {"Link": {}}, "content": {"application/json": {"schema": {"type": "array", "items": {}}}}}},
            }
        },
        "/orders/{id}": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {"type": "object"}}}}}}},
        "/health": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}}}}}},
        "/orders:export": {"post": {"responses": {}}},
    },
    "components": {
        "schemas": {"OrderList": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}}, "Order": {"type": "object"}},
        "parameters": {"Cursor": {"name": "cursor", "in": "query"}},
    },
}


class SpecLoadingTests(SimpleTestCase):
    def test_json_and_yaml(self):
        self.assertEqual(load_spec(json.dumps(SPEC))["openapi"], "3.0.3")
        self.assertEqual(load_spec("openapi: 3.1.0\npaths: {}\n")["openapi"], "3.1.0")

    def test_swagger_2_is_refused(self):
        with self.assertRaisesMessage(ApiRequestError, "Swagger 2"):
            load_spec('{"swagger": "2.0"}')

    def test_yaml_aliases_are_refused(self):
        with self.assertRaises(ApiRequestError):
            load_spec("openapi: 3.0.0\na: &x [1, 2]\nb: *x\n")

    def test_not_a_spec(self):
        with self.assertRaises(ApiRequestError):
            load_spec("[1, 2]")

    def test_detect_records_path(self):
        self.assertEqual(detect_records_path([{"a": 1}]), "")
        self.assertEqual(detect_records_path({"meta": {}, "results": []}), "results")
        self.assertEqual(detect_records_path({"page": {"items": []}}), "page.items")
        self.assertIsNone(detect_records_path({"ok": True}))


class DiscoveryApiTestBase(ApiHttpTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        DBType.objects.filter(code__in=["rest_api", "odata"]).update(is_active=True)
        org = Organization.objects.create(name="Acme", slug="acme")
        self.owner = self._member("owner", org, UserProjectRole.Role.OWNER)
        self.project = Project.objects.create(organization=org, name="W", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        self.viewer = self._member("viewer", org, None)
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)
        self.auth_as(self.owner)

    def _member(self, username, org, _role):
        user = User.objects.create_user(username=username, password=PASSWORD)
        OrganizationMembership.objects.create(user=user, organization=org, role=OrganizationMembership.Role.MEMBER)
        return user

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": PASSWORD})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def datasource(self, code, **connection):
        datasource = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code=code), name=code, created_by=self.owner
        )
        ApiConnection.objects.create(datasource=datasource, **{"base_url": "https://api.example.com/v1", **connection})
        return datasource


class OpenApiDiscoveryTests(DiscoveryApiTestBase):
    def setUp(self):
        super().setUp()
        self.ds = self.datasource("rest_api", auth_type="bearer", auth_secret_encrypted="tok")
        self.url = f"/api/v1/datasources/{self.ds.id}/discover/"

    def discover_upload(self):
        document = SimpleUploadedFile("openapi.json", json.dumps(SPEC).encode(), content_type="application/json")
        return self.client.post(self.url, {"document": document}, format="multipart")

    def test_proposals_from_an_uploaded_document(self):
        ApiEndpoint.objects.create(datasource=self.ds, name="my_orders", path="/shop/orders")
        response = self.discover_upload()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        proposals = {p["path"]: p for p in response.data["proposals"]}
        # The server path goes one level below the base URL: prefixed.
        self.assertEqual(set(proposals), {"/shop/orders", "/shop/customers", "/shop/events", "/shop/logs"})

        orders = proposals["/shop/orders"]
        self.assertEqual((orders["name"], orders["records_path"], orders["already_exists"]), ("my_orders", "", True))
        self.assertEqual(orders["pagination"], {"type": "page", "page_param": "page", "page_size": 100, "size_param": "per_page"})
        self.assertEqual(proposals["/shop/customers"]["records_path"], "data")
        self.assertEqual(
            proposals["/shop/customers"]["pagination"], {"type": "cursor", "cursor_param": "cursor", "cursor_path": "next_cursor"}
        )
        self.assertEqual(proposals["/shop/events"]["records_path"], "meta.items")
        self.assertEqual(proposals["/shop/events"]["pagination"]["type"], "offset")
        self.assertEqual(proposals["/shop/logs"]["pagination"], {"type": "link_header"})
        self.assertEqual(len(response.data["warnings"]), 2)  # one path-parameter endpoint, one non-list
        self.assertEqual(ApiEndpoint.objects.count(), 1)  # proposals only

    def test_spec_on_the_api_is_fetched_with_its_authentication(self):
        self.api.add("GET", "https://api.example.com/v1/openapi.json", json_body=SPEC)
        response = self.client.post(self.url, {"url": "/openapi.json"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self.api.calls[0].headers["Authorization"], "Bearer tok")

    def test_spec_elsewhere_is_fetched_bare(self):
        self.api.add("GET", "https://docs.example.org/spec.yaml", text="openapi: 3.0.0\npaths: {}\n")
        response = self.client.post(self.url, {"url": "https://docs.example.org/spec.yaml"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertNotIn("Authorization", self.api.calls[0].headers)

    def test_spec_on_a_private_host_is_refused(self):
        self.resolutions["intranet.example.org"] = ["10.1.2.3"]
        response = self.client.post(self.url, {"url": "https://intranet.example.org/openapi.json"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn("private", response.data["detail"])
        self.assertEqual(self.api.calls, [])

    def test_viewer_cannot_discover(self):
        self.auth_as(self.viewer)
        self.assertEqual(self.discover_upload().status_code, status.HTTP_403_FORBIDDEN)

    def test_sql_datasource_has_nothing_to_discover(self):
        sql = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code="postgresql"), name="db", host="h", port=5432,
            database_name="d", username="u", password_encrypted="p", created_by=self.owner,
        )
        response = self.client.post(f"/api/v1/datasources/{sql.id}/discover/", {"url": "/x"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ODataDiscoveryTests(DiscoveryApiTestBase):
    def test_one_proposal_per_entity_set(self):
        ds = self.datasource("odata")
        ApiEndpoint.objects.create(datasource=ds, name="orders", group="odata", path="Orders", pagination={"type": "odata"})
        self.api.add("GET", "https://api.example.com/v1/$metadata", text=V4_METADATA)
        response = self.client.post(f"/api/v1/datasources/{ds.id}/discover/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        proposals = {p["path"]: p for p in response.data["proposals"]}
        self.assertEqual(set(proposals), {"Orders", "SpecialOrders", "Customers"})
        self.assertTrue(proposals["Orders"]["already_exists"])
        customers = proposals["Customers"]
        self.assertEqual(
            (customers["name"], customers["group"], customers["primary_key"], customers["odata_entity_type"]),
            ("customers", "container", ["CustomerID"], "Shop.Model.Customer"),
        )


class TryEndpointTests(DiscoveryApiTestBase):
    def setUp(self):
        super().setUp()
        self.ds = self.datasource("rest_api")
        self.url = f"/api/v1/datasources/{self.ds.id}/endpoints/try/"

    def test_try_detects_the_records_and_shows_the_tables(self):
        self.api.add(
            "GET", "https://api.example.com/v1/orders", json_body={"data": ORDERS, "next": "https://api.example.com/v1/orders?p=2"}
        )
        response = self.client.post(self.url, {"path": "/orders", "primary_key": ["id"]}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertTrue(response.data["ok"])
        self.assertEqual(response.data["detected_records_path"], "data")
        self.assertEqual(len(response.data["records"]), 2)
        tables = {t["name"]: t for t in response.data["tables"]}
        self.assertEqual(set(tables), {"preview", "preview__lines", "preview__lines__taxes"})
        self.assertIn("next_url", " ".join(response.data["pagination"]["hints"]))
        self.assertIn('"data"', response.data["raw"])
        self.assertEqual(ApiEndpoint.objects.count(), 0)

    def test_an_existing_endpoints_name_can_be_tried(self):
        ApiEndpoint.objects.create(datasource=self.ds, name="orders", path="/orders")
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=ORDERS)
        response = self.client.post(self.url, {"name": "orders", "path": "/orders"}, format="json")
        self.assertTrue(response.data["ok"], response.data)

    def test_failure_is_reported_not_raised(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=401)
        response = self.client.post(self.url, {"path": "/orders"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["ok"])
        self.assertIn("401", response.data["message"])

    def test_invalid_configuration_is_refused_before_calling(self):
        response = self.client.post(self.url, {"path": "https://evil.example.com/x"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.api.calls, [])


class BulkCreateTests(DiscoveryApiTestBase):
    def post(self, ds, endpoints):
        return self.client.post(f"/api/v1/datasources/{ds.id}/endpoints/bulk-create/", {"endpoints": endpoints}, format="json")

    def test_proposals_are_created_with_their_origin(self):
        ds = self.datasource("odata")
        response = self.post(ds, [
            {"name": "orders", "group": "container", "path": "Orders", "pagination": {"type": "odata"},
             "primary_key": ["OrderID"], "odata_entity_type": "Shop.Model.Order", "source": "odata_metadata",
             "summary": "ignored", "already_exists": False},
            {"name": "customers", "group": "container", "path": "Customers", "source": "odata_metadata"},
        ])
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        orders = ApiEndpoint.objects.get(name="orders")
        self.assertEqual((orders.source, orders.odata_entity_type), ("odata_metadata", "Shop.Model.Order"))

    def test_all_or_nothing(self):
        ds = self.datasource("rest_api")
        response = self.post(ds, [
            {"name": "orders", "path": "/orders"},
            {"name": "bad", "path": "https://evil.example.com/"},
        ])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ApiEndpoint.objects.count(), 0)

    def test_the_same_name_twice_is_refused(self):
        ds = self.datasource("rest_api")
        response = self.post(ds, [{"name": "orders", "path": "/a"}, {"name": "orders", "path": "/b"}])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Twice", str(response.data["detail"]))

    def test_an_entity_type_on_a_rest_endpoint_is_refused(self):
        ds = self.datasource("rest_api")
        response = self.post(ds, [{"name": "orders", "path": "/orders", "odata_entity_type": "X.Y"}])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_viewer_cannot_create(self):
        ds = self.datasource("rest_api")
        self.auth_as(self.viewer)
        self.assertEqual(self.post(ds, [{"name": "orders", "path": "/orders"}]).status_code, status.HTTP_403_FORBIDDEN)
