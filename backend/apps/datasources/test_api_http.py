"""API datasources, step 3 (API_DATASOURCES.md): the HTTP client —
host guard and address pinning, authentication, redirects, limits,
pagination — and the REST/OData connection tests.

No real network: `FakeApi` replaces `HTTPAdapter.send`, the *parent* of the
pinning adapter, so the pinning itself (resolve, validate, rewrite to the
address) still runs on every request."""

import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

import requests
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from requests.adapters import HTTPAdapter
from requests.cookies import cookiejar_from_dict
from requests.structures import CaseInsensitiveDict
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .api import limits
from .api.fetch import fetch_records
from .api.http import ApiClient, ApiRequestError, BlockedTarget, _PinnedAdapter
from .connectors import ODataConnector, RestApiConnector, get_connector
from .connectors import test_connection as check_connection
from .connectors.api import detect_odata_version
from .models import ApiConnection, DataSource, DBType

PUBLIC_IP = "93.184.216.34"
PASSWORD = "pw123456789"

V4_METADATA = '<?xml version="1.0"?><edmx:Edmx Version="4.0" xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx">'
V2_METADATA = (
    '<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">'
    '<edmx:DataServices m:DataServiceVersion="2.0">'
)


class FakeApi:
    """Routes by (method, Host header, path) to queued responses; the last
    response for a route repeats. Records every request as sent on the wire."""

    def __init__(self):
        self.routes = {}
        self.calls = []

    def add(self, method, url, *, status=200, json_body=None, text="", headers=None, cookies=None):
        parts = urlsplit(url)
        body = json.dumps(json_body) if json_body is not None else text
        self.routes.setdefault((method, parts.netloc, parts.path), []).append(
            (status, body, headers or {}, cookies or {})
        )
        return self

    def send(self, adapter, request, **kwargs):
        parts = urlsplit(request.url)
        host = request.headers["Host"]
        body = request.body.decode() if isinstance(request.body, bytes) else request.body
        self.calls.append(
            SimpleNamespace(
                method=request.method,
                host=host,
                connected_to=parts.hostname,
                path=parts.path,
                params=dict(parse_qsl(parts.query)),
                headers=dict(request.headers),
                body=body,
            )
        )
        queue = self.routes.get((request.method, host, parts.path))
        if not queue:
            raise AssertionError(f"Unexpected {request.method} {host}{parts.path}")
        status_code, text, headers, cookies = queue.pop(0) if len(queue) > 1 else queue[0]
        response = requests.Response()
        response.status_code = status_code
        response.headers = CaseInsensitiveDict(headers)
        response._content = text.encode()
        response._content_consumed = True
        response.url = request.url
        response.request = request
        response.cookies = cookiejar_from_dict(cookies)
        return response


class ApiHttpTestMixin:
    """Every test runs against FakeApi with every host resolving publicly,
    unless the test says otherwise through `self.resolutions`."""

    def setUp(self):
        super().setUp()
        self.api = FakeApi()
        self.resolutions = {}
        fake = self.api

        def fake_send(adapter, request, **kwargs):
            return fake.send(adapter, request, **kwargs)

        def fake_getaddrinfo(host, port, *args, **kwargs):
            return [(2, 1, 6, "", (ip, port)) for ip in self.resolutions.get(host, [PUBLIC_IP])]

        for patcher in (
            patch.object(HTTPAdapter, "send", fake_send),
            patch("apps.datasources.api.http.socket.getaddrinfo", side_effect=fake_getaddrinfo),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def connection(self, **fields):
        return ApiConnection(**{"base_url": "https://api.example.com/v1", "auth_type": "none", **fields})


class PinningAndHostGuardTests(ApiHttpTestMixin, SimpleTestCase):
    def test_request_goes_to_the_validated_address_with_the_real_host(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[])
        with ApiClient(self.connection()) as client:
            client.get("orders")
        call = self.api.calls[0]
        self.assertEqual(call.connected_to, PUBLIC_IP)
        self.assertEqual(call.host, "api.example.com")

    def test_tls_is_checked_against_the_real_hostname(self):
        # Pinning must not weaken TLS: SNI and certificate matching use the
        # hostname, while the socket goes to the address.
        request = requests.Request("GET", f"https://{PUBLIC_IP}/v1").prepare()
        request.pinned_hostname = "api.example.com"
        _, pool_kwargs = _PinnedAdapter().build_connection_pool_key_attributes(request, True)
        self.assertEqual(pool_kwargs["server_hostname"], "api.example.com")
        self.assertEqual(pool_kwargs["assert_hostname"], "api.example.com")

    def test_private_address_is_refused_before_connecting(self):
        self.resolutions["api.example.com"] = ["10.0.0.5"]
        with self.assertRaises(BlockedTarget):
            with ApiClient(self.connection()) as client:
                client.get("orders")
        self.assertEqual(self.api.calls, [])

    def test_one_private_record_among_public_ones_is_enough_to_refuse(self):
        self.resolutions["api.example.com"] = [PUBLIC_IP, "169.254.169.254"]
        with self.assertRaises(BlockedTarget):
            with ApiClient(self.connection()) as client:
                client.get("orders")

    def test_allow_listed_private_host_is_reached(self):
        self.resolutions["sap-b1.local"] = ["10.0.0.5"]
        self.api.add("GET", "http://sap-b1.local:50000/b1s/v1/Items", json_body={"value": []})
        with self.settings(DATASOURCES_ALLOWED_PRIVATE_HOSTS="sap-b1.local"):
            with ApiClient(self.connection(base_url="http://sap-b1.local:50000/b1s/v1")) as client:
                client.get("Items")
        self.assertEqual(self.api.calls[0].connected_to, "10.0.0.5")
        self.assertEqual(self.api.calls[0].host, "sap-b1.local:50000")

    def test_plain_http_is_refused_for_a_public_host(self):
        with self.assertRaises(ApiRequestError):
            with ApiClient(self.connection(base_url="http://api.example.com")) as client:
                client.get("orders")
        self.assertEqual(self.api.calls, [])

    def test_an_absolute_url_off_the_api_origin_is_never_followed(self):
        with ApiClient(self.connection()) as client:
            with self.assertRaises(ApiRequestError):
                client.get("https://evil.example.com/steal")
        self.assertEqual(self.api.calls, [])

    def test_same_origin_redirect_is_followed(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=302, headers={"Location": "/v2/orders"})
        self.api.add("GET", "https://api.example.com/v2/orders", json_body=[{"id": 1}])
        with ApiClient(self.connection()) as client:
            self.assertEqual(client.get("orders").json(), [{"id": 1}])

    def test_redirect_to_another_host_is_refused(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=302, headers={"Location": "https://evil.example.com/"})
        with ApiClient(self.connection()) as client:
            with self.assertRaisesMessage(ApiRequestError, "another host"):
                client.get("orders")
        self.assertEqual(len(self.api.calls), 1)

    def test_error_status_names_the_problem_not_the_body(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=401, text="internal detail: db-prod-3")
        with ApiClient(self.connection()) as client:
            with self.assertRaises(ApiRequestError) as caught:
                client.get("orders")
        self.assertIn("401", str(caught.exception))
        self.assertNotIn("db-prod-3", str(caught.exception))


class AuthenticationTests(ApiHttpTestMixin, SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[])

    def headers_sent(self, connection):
        with ApiClient(connection) as client:
            client.get("orders")
        return self.api.calls[-1]

    def test_api_key_in_a_header(self):
        call = self.headers_sent(
            self.connection(auth_type="api_key", auth_params={"name": "X-Api-Key", "location": "header"}, auth_secret_encrypted="k1")
        )
        self.assertEqual(call.headers["X-Api-Key"], "k1")

    def test_api_key_in_the_query(self):
        call = self.headers_sent(
            self.connection(auth_type="api_key", auth_params={"name": "apikey", "location": "query"}, auth_secret_encrypted="k1")
        )
        self.assertEqual(call.params["apikey"], "k1")

    def test_bearer(self):
        call = self.headers_sent(self.connection(auth_type="bearer", auth_secret_encrypted="t1"))
        self.assertEqual(call.headers["Authorization"], "Bearer t1")

    def test_basic(self):
        call = self.headers_sent(self.connection(auth_type="basic", auth_params={"username": "u"}, auth_secret_encrypted="p"))
        self.assertTrue(call.headers["Authorization"].startswith("Basic "))

    def test_oauth2_client_credentials_fetches_a_token_first(self):
        self.api.add("POST", "https://login.example.com/token", json_body={"access_token": "tok-9"})
        connection = self.connection(
            auth_type="oauth2_client_credentials",
            auth_params={"token_url": "https://login.example.com/token", "client_id": "app", "scope": "api/.default"},
            auth_secret_encrypted="shh",
            default_headers={"X-Tenant": "acme"},
        )
        call = self.headers_sent(connection)
        self.assertEqual(call.headers["Authorization"], "Bearer tok-9")

        token_call = self.api.calls[0]
        self.assertEqual(dict(parse_qsl(token_call.body))["client_secret"], "shh")
        # The API's own headers never travel to the token endpoint.
        self.assertNotIn("X-Tenant", token_call.headers)

    def test_token_endpoint_on_a_private_address_is_refused(self):
        self.resolutions["login.example.com"] = ["127.0.0.1"]
        connection = self.connection(
            auth_type="oauth2_client_credentials",
            auth_params={"token_url": "https://login.example.com/token", "client_id": "app"},
            auth_secret_encrypted="shh",
        )
        with self.assertRaises(BlockedTarget):
            with ApiClient(connection):
                pass

    def test_session_login_sends_its_cookie_to_the_api_and_logs_out(self):
        self.api.add("POST", "https://api.example.com/v1/Login", json_body={}, cookies={"B1SESSION": "abc", "ROUTEID": ".node1"})
        self.api.add("POST", "https://api.example.com/v1/Logout", status=204)
        connection = self.connection(
            auth_type="session_login",
            auth_params={
                "login_path": "/Login",
                "logout_path": "/Logout",
                "username": "manager",
                "extra_body": {"CompanyDB": "SBODEMO"},
            },
            auth_secret_encrypted="pw",
        )
        call = self.headers_sent(connection)

        login = self.api.calls[0]
        self.assertEqual(json.loads(login.body), {"CompanyDB": "SBODEMO", "UserName": "manager", "Password": "pw"})
        self.assertIn("B1SESSION=abc", call.headers["Cookie"])
        self.assertEqual(self.api.calls[-1].path, "/v1/Logout")


class LimitsTests(ApiHttpTestMixin, SimpleTestCase):
    def test_short_retry_after_is_retried_once(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=429, headers={"Retry-After": "2"})
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[{"id": 1}])
        waits = []
        with ApiClient(self.connection(), sleep=waits.append) as client:
            self.assertEqual(client.get("orders").json(), [{"id": 1}])
        self.assertEqual(waits, [2])

    def test_long_retry_after_fails_instead_of_waiting(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=429, headers={"Retry-After": "60"})
        waits = []
        with ApiClient(self.connection(), sleep=waits.append) as client:
            with self.assertRaisesMessage(ApiRequestError, "rate limit"):
                client.get("orders")
        self.assertEqual(waits, [])

    def test_a_second_429_is_not_retried(self):
        self.api.add("GET", "https://api.example.com/v1/orders", status=429, headers={"Retry-After": "1"})
        with ApiClient(self.connection(), sleep=lambda s: None) as client:
            with self.assertRaises(ApiRequestError):
                client.get("orders")
        self.assertEqual(len(self.api.calls), 2)

    def test_an_oversized_response_is_cut_off(self):
        self.api.add("GET", "https://api.example.com/v1/orders", text="x" * 2048)
        with patch.object(limits, "MAX_PAGE_BYTES", 1024):
            with ApiClient(self.connection()) as client:
                with self.assertRaisesMessage(ApiRequestError, "larger than"):
                    client.get("orders")

    def test_bytes_are_budgeted_across_the_whole_operation(self):
        self.api.add("GET", "https://api.example.com/v1/orders", text="x" * 600)
        with patch.object(limits, "MAX_TOTAL_BYTES", 1000):
            with ApiClient(self.connection()) as client:
                client.get("orders")
                with self.assertRaisesMessage(ApiRequestError, "operation read more"):
                    client.get("orders")


class PaginationTests(ApiHttpTestMixin, SimpleTestCase):
    def fetch(self, endpoint, max_records=100, is_odata=False, **connection):
        with ApiClient(self.connection(**connection)) as client:
            return fetch_records(client, endpoint, max_records, is_odata=is_odata)

    def endpoint(self, path="/orders", pagination=None, records_path="", query_params=None):
        return SimpleNamespace(
            path=path, pagination=pagination or {"type": "none"}, records_path=records_path, query_params=query_params or {}
        )

    def test_no_pagination_with_a_records_path(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"data": {"items": [{"id": 1}, {"id": 2}]}})
        result = self.fetch(self.endpoint(records_path="data.items"))
        self.assertEqual((len(result.records), result.complete, result.pages), (2, True, 1))

    def test_an_object_response_without_records_path_says_where_the_arrays_are(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"results": [], "meta": {}})
        with self.assertRaisesMessage(ApiRequestError, "arrays found: results"):
            self.fetch(self.endpoint())

    def test_page_number_pagination_stops_on_a_short_page(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[{"id": 1}, {"id": 2}])
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[{"id": 3}])
        result = self.fetch(self.endpoint(pagination={"type": "page", "page_param": "page", "size_param": "per_page", "page_size": 2}))
        self.assertEqual([r["id"] for r in result.records], [1, 2, 3])
        self.assertTrue(result.complete)
        self.assertEqual([c.params["page"] for c in self.api.calls], ["1", "2"])
        self.assertEqual(self.api.calls[0].params["per_page"], "2")

    def test_offset_pagination(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[{"id": 1}, {"id": 2}])
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[])
        self.fetch(self.endpoint(pagination={"type": "offset", "offset_param": "skip", "limit_param": "take", "page_size": 2}))
        self.assertEqual([c.params["skip"] for c in self.api.calls], ["0", "2"])

    def test_cursor_pagination(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"items": [{"id": 1}], "next": "c2"})
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"items": [{"id": 2}], "next": None})
        result = self.fetch(
            self.endpoint(records_path="items", pagination={"type": "cursor", "cursor_param": "after", "cursor_path": "next"})
        )
        self.assertEqual(len(result.records), 2)
        self.assertEqual(self.api.calls[1].params["after"], "c2")

    def test_link_header_pagination(self):
        self.api.add(
            "GET", "https://api.example.com/v1/orders", json_body=[{"id": 1}],
            headers={"Link": '<https://api.example.com/v1/orders?page=2>; rel="next"'},
        )
        self.api.add("GET", "https://api.example.com/v1/orders", json_body=[{"id": 2}])
        result = self.fetch(self.endpoint(pagination={"type": "link_header"}))
        self.assertEqual(len(result.records), 2)
        self.assertEqual(self.api.calls[1].params, {"page": "2"})

    def test_next_url_off_the_api_origin_is_refused(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"items": [{"id": 1}], "next": "https://evil.example.com/p2"})
        with self.assertRaisesMessage(ApiRequestError, "outside its own origin"):
            self.fetch(self.endpoint(records_path="items", pagination={"type": "next_url", "next_path": "next"}))

    def test_cap_stops_the_fetch_and_marks_it_incomplete(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"items": [{"id": i} for i in range(3)], "next": "c"})
        result = self.fetch(
            self.endpoint(records_path="items", pagination={"type": "cursor", "cursor_param": "after", "cursor_path": "next"}),
            max_records=5,
        )
        self.assertEqual((len(result.records), result.complete), (5, False))

    def test_a_looping_pagination_stops_at_max_pages(self):
        self.api.add("GET", "https://api.example.com/v1/orders", json_body={"items": [{"id": 1}], "next": "same"})
        with patch.object(limits, "MAX_PAGES", 3):
            result = self.fetch(
                self.endpoint(records_path="items", pagination={"type": "cursor", "cursor_param": "after", "cursor_path": "next"})
            )
        self.assertEqual((result.pages, result.complete), (3, False))

    def test_odata_v4_follows_next_links_and_asks_for_one_extra_record(self):
        self.api.add(
            "GET", "https://api.example.com/v1/Orders",
            json_body={"value": [{"id": 1}], "@odata.nextLink": "https://api.example.com/v1/Orders?$skiptoken=2"},
        )
        self.api.add("GET", "https://api.example.com/v1/Orders", json_body={"value": [{"id": 2}]})
        result = self.fetch(self.endpoint(path="Orders", pagination={"type": "odata"}), max_records=10, is_odata=True)
        self.assertEqual((len(result.records), result.complete), (2, True))
        self.assertEqual(self.api.calls[0].params["$top"], "11")
        self.assertEqual(self.api.calls[0].headers["Prefer"], "odata.maxpagesize=11")
        self.assertEqual(self.api.calls[1].params, {"$skiptoken": "2"})

    def test_odata_top_overshoot_means_incomplete(self):
        self.api.add("GET", "https://api.example.com/v1/Orders", json_body={"value": [{"id": i} for i in range(4)]})
        result = self.fetch(self.endpoint(path="Orders", pagination={"type": "odata"}), max_records=3, is_odata=True)
        self.assertEqual((len(result.records), result.complete), (3, False))

    def test_odata_v2_verbose_format(self):
        self.api.add(
            "GET", "https://api.example.com/v1/Orders",
            json_body={"d": {"results": [{"id": 1}], "__next": "https://api.example.com/v1/Orders?$skiptoken=1"}},
        )
        self.api.add("GET", "https://api.example.com/v1/Orders", json_body={"d": {"results": [{"id": 2}]}})
        result = self.fetch(self.endpoint(path="Orders", pagination={"type": "odata"}), is_odata=True)
        self.assertEqual(len(result.records), 2)


class ODataVersionTests(SimpleTestCase):
    def test_v4(self):
        self.assertEqual(detect_odata_version(V4_METADATA), "4")

    def test_v2(self):
        self.assertEqual(detect_odata_version(V2_METADATA), "2")

    def test_v3_is_refused(self):
        with self.assertRaisesMessage(ApiRequestError, "v3"):
            detect_odata_version(V2_METADATA.replace("2.0", "3.0"))

    def test_not_metadata(self):
        with self.assertRaisesMessage(ApiRequestError, "EDMX"):
            detect_odata_version("<html><body>Login</body></html>")


class ConnectorTestConnectionTests(ApiHttpTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        owner = User.objects.create_user(username="owner", password=PASSWORD)
        org = Organization.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(organization=org, name="W", owner=owner)
        self.owner = owner

    def make_datasource(self, code, **connection):
        datasource = DataSource.objects.create(
            project=self.project, db_type=DBType.objects.get(code=code), name=code, created_by=self.owner
        )
        ApiConnection.objects.create(datasource=datasource, **{"base_url": "https://api.example.com/v1", **connection})
        return datasource

    def test_registry_maps_api_codes_to_their_connectors(self):
        self.assertIsInstance(get_connector(self.make_datasource("rest_api")), RestApiConnector)
        self.assertIsInstance(get_connector(self.make_datasource("odata")), ODataConnector)

    def test_rest_calls_the_health_path(self):
        self.api.add("GET", "https://api.example.com/v1/health", text="ok")
        self.assertEqual(check_connection(self.make_datasource("rest_api", health_path="/health")), (True, ""))

    def test_rest_reports_refused_credentials(self):
        self.api.add("GET", "https://api.example.com/v1", status=401)
        ok, message = check_connection(self.make_datasource("rest_api"))
        self.assertFalse(ok)
        self.assertIn("401", message)

    def test_odata_detects_and_stores_its_version(self):
        self.api.add("GET", "https://api.example.com/v1/$metadata", text=V2_METADATA)
        datasource = self.make_datasource("odata")
        self.assertEqual(check_connection(datasource), (True, ""))
        datasource.api_connection.refresh_from_db()
        self.assertEqual(datasource.api_connection.odata_version, "2")

    def test_odata_on_a_non_odata_url_fails(self):
        self.api.add("GET", "https://api.example.com/v1/$metadata", text="<html>nope</html>")
        ok, message = check_connection(self.make_datasource("odata"))
        self.assertFalse(ok)
        self.assertIn("EDMX", message)


class AdHocApiConnectionTestTests(ApiHttpTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.rest_type = DBType.objects.get(code="rest_api")
        DBType.objects.filter(code__in=["rest_api", "odata"]).update(is_active=True)
        org = Organization.objects.create(name="Acme", slug="acme")
        self.owner = User.objects.create_user(username="owner", password=PASSWORD)
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(organization=org, name="W", owner=self.owner)
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)
        login = self.client.post("/api/v1/auth/login/", {"username": "owner", "password": PASSWORD})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def post(self, **connection):
        return self.client.post(
            "/api/v1/datasources/test-connection/",
            {
                "project": self.project.id,
                "db_type_id": self.rest_type.id,
                "api_connection": {"base_url": "https://api.example.com/v1", "auth_type": "none", **connection},
            },
            format="json",
        )

    def test_success(self):
        self.api.add("GET", "https://api.example.com/v1", text="ok")
        response = self.post()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["ok"])

    def test_private_host_is_refused_with_its_reason(self):
        self.resolutions["api.example.com"] = ["10.0.0.5"]
        response = self.post()
        self.assertFalse(response.data["ok"])
        self.assertIn("private", response.data["message"])
        self.assertEqual(self.api.calls, [])

    def test_other_failures_answer_generically(self):
        self.api.add("GET", "https://api.example.com/v1", status=401)
        response = self.post()
        self.assertFalse(response.data["ok"])
        self.assertNotIn("401", response.data["message"])

    def test_api_type_needs_an_api_connection(self):
        response = self.client.post(
            "/api/v1/datasources/test-connection/",
            {"project": self.project.id, "db_type_id": self.rest_type.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("api_connection", str(response.data["detail"]))
