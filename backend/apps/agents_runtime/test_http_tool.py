"""Tests for the `http_tool` node.

The node makes a real outbound call, so `requests.request` is always mocked and
`socket.getaddrinfo` is patched to control what a host resolves to — that's how
the SSRF guard (`_validate_url`) is exercised without touching the network.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from . import http_tool
from .http_tool import HttpToolError, SecretResolutionError, _extract, _resolve_secrets, _validate_url, http_tool_node


def _node(config=None, label="Call API"):
    # http_tool_node reads `.config`/`.label` and `.workflow.project_id` (for the
    # secret store) — a stand-in avoids the DB; `_project_secrets` is patched.
    return SimpleNamespace(config=config or {}, label=label, workflow=SimpleNamespace(project_id=1))


def _resolves_to(*ips):
    # Shape socket.getaddrinfo returns: (family, type, proto, canonname, sockaddr)
    return [(2, 1, 6, "", (ip, 0)) for ip in ips]


def _response(status_code=200, text="OK"):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.ok = 200 <= status_code < 300
    return resp


class ValidateUrlTests(SimpleTestCase):
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_public_host_is_allowed(self, mock_gai):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        self.assertEqual(_validate_url("https://example.com/x"), "example.com")

    def test_non_http_scheme_is_rejected(self):
        with self.assertRaises(HttpToolError):
            _validate_url("ftp://example.com")
        with self.assertRaises(HttpToolError):
            _validate_url("file:///etc/passwd")

    def test_missing_host_is_rejected(self):
        with self.assertRaises(HttpToolError):
            _validate_url("https://")

    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_loopback_is_blocked(self, mock_gai):
        mock_gai.return_value = _resolves_to("127.0.0.1")
        with self.assertRaises(HttpToolError):
            _validate_url("http://localhost/admin")

    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_private_address_is_blocked(self, mock_gai):
        mock_gai.return_value = _resolves_to("10.0.0.5")
        with self.assertRaises(HttpToolError):
            _validate_url("http://internal.svc/x")

    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_cloud_metadata_link_local_is_blocked(self, mock_gai):
        mock_gai.return_value = _resolves_to("169.254.169.254")
        with self.assertRaises(HttpToolError):
            _validate_url("http://169.254.169.254/latest/meta-data/")

    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_any_private_ip_among_resolved_blocks_the_whole_host(self, mock_gai):
        # DNS-rebinding shape: one public IP, one private — must still block.
        mock_gai.return_value = _resolves_to("93.184.216.34", "192.168.1.10")
        with self.assertRaises(HttpToolError):
            _validate_url("http://sneaky.example/x")

    @override_settings(AGENTS_HTTP_TOOL_ALLOWED_DOMAINS="api.example.com, trusted.org")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_allowlist_permits_exact_and_subdomain(self, mock_gai):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        self.assertEqual(_validate_url("https://api.example.com/x"), "api.example.com")
        self.assertEqual(_validate_url("https://v2.trusted.org/x"), "v2.trusted.org")

    @override_settings(AGENTS_HTTP_TOOL_ALLOWED_DOMAINS="api.example.com")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_allowlist_blocks_host_not_listed(self, mock_gai):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        with self.assertRaises(HttpToolError):
            _validate_url("https://evil.com/x")


class ExtractTests(SimpleTestCase):
    def test_no_path_returns_raw_text(self):
        self.assertEqual(_extract('{"a": 1}', None), '{"a": 1}')

    def test_top_level_string_key(self):
        self.assertEqual(_extract('{"answer": "hi"}', "answer"), "hi")

    def test_top_level_object_key_is_json_encoded(self):
        self.assertEqual(_extract('{"data": {"x": 1}}', "data"), '{"x": 1}')

    def test_missing_key_falls_back_to_raw(self):
        self.assertEqual(_extract('{"a": 1}', "b"), '{"a": 1}')

    def test_non_json_body_falls_back_to_raw(self):
        self.assertEqual(_extract("not json", "answer"), "not json")


class HttpToolNodeTests(SimpleTestCase):
    def setUp(self):
        # No DB in SimpleTestCase — stub the secret lookup to an empty store so
        # these tests exercise the request path, not the secret table.
        patcher = patch("apps.agents_runtime.http_tool._project_secrets", return_value={})
        self.addCleanup(patcher.stop)
        patcher.start()

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_successful_get(self, mock_gai, mock_request):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(200, '{"answer": "42"}')
        node = _node({"url": "https://example.com/x", "method": "GET", "response_path": "answer"})

        result = http_tool_node({}, node)

        output = result["node_outputs"]["Call API"]
        self.assertEqual(output, {"kind": "http_tool", "status_code": 200, "body": "42", "error": ""})
        # Redirects disabled so a 3xx can't bounce to a blocked target.
        self.assertFalse(mock_request.call_args.kwargs["allow_redirects"])

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_post_sends_body_and_headers(self, mock_gai, mock_request):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(201, "created")
        node = _node(
            {
                "url": "https://example.com/x",
                "method": "POST",
                "headers": {"Authorization": "Bearer t"},
                "body": '{"q": 1}',
            }
        )

        result = http_tool_node({}, node)

        kwargs = mock_request.call_args.kwargs
        self.assertEqual(mock_request.call_args.args[0], "POST")
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer t"})
        self.assertEqual(kwargs["data"], b'{"q": 1}')
        self.assertEqual(result["node_outputs"]["Call API"]["status_code"], 201)

    def test_missing_url_fails_gracefully(self):
        result = http_tool_node({}, _node({"url": ""}))
        output = result["node_outputs"]["Call API"]
        self.assertEqual(output["status_code"], 0)
        self.assertIn("No URL", output["error"])

    def test_unsupported_method_fails_gracefully(self):
        result = http_tool_node({}, _node({"url": "https://example.com", "method": "TRACE"}))
        self.assertIn("Unsupported method", result["node_outputs"]["Call API"]["error"])

    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_blocked_url_never_makes_a_request(self, mock_gai):
        mock_gai.return_value = _resolves_to("127.0.0.1")
        with patch("apps.agents_runtime.http_tool.requests.request") as mock_request:
            result = http_tool_node({}, _node({"url": "http://localhost/x"}))
            mock_request.assert_not_called()
        output = result["node_outputs"]["Call API"]
        self.assertEqual(output["status_code"], 0)
        self.assertIn("private/internal", output["error"])

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_non_2xx_is_a_bounded_error_not_a_crash(self, mock_gai, mock_request):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(500, "boom")
        result = http_tool_node({}, _node({"url": "https://example.com/x"}))
        output = result["node_outputs"]["Call API"]
        self.assertEqual(output["status_code"], 500)
        self.assertEqual(output["error"], "HTTP 500")

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_request_exception_fails_gracefully(self, mock_gai, mock_request):
        import requests

        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.side_effect = requests.Timeout("too slow")
        result = http_tool_node({}, _node({"url": "https://example.com/x"}))
        output = result["node_outputs"]["Call API"]
        self.assertEqual(output["status_code"], 0)
        self.assertIn("Request failed", output["error"])

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    def test_oversized_body_is_truncated(self, mock_gai, mock_request):
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(200, "x" * (http_tool._MAX_BODY_CHARS + 500))
        result = http_tool_node({}, _node({"url": "https://example.com/x"}))
        self.assertEqual(len(result["node_outputs"]["Call API"]["body"]), http_tool._MAX_BODY_CHARS)


class SecretResolutionUnitTests(SimpleTestCase):
    def test_replaces_a_known_secret(self):
        self.assertEqual(_resolve_secrets("Bearer {{secrets.TOKEN}}", {"TOKEN": "abc"}), "Bearer abc")

    def test_tolerates_inner_whitespace(self):
        self.assertEqual(_resolve_secrets("{{ secrets.TOKEN }}", {"TOKEN": "abc"}), "abc")

    def test_replaces_multiple_secrets(self):
        out = _resolve_secrets("{{secrets.A}}-{{secrets.B}}", {"A": "1", "B": "2"})
        self.assertEqual(out, "1-2")

    def test_unknown_secret_raises_never_leaves_placeholder(self):
        with self.assertRaises(SecretResolutionError):
            _resolve_secrets("{{secrets.MISSING}}", {"TOKEN": "abc"})

    def test_non_string_and_plain_text_pass_through(self):
        self.assertIsNone(_resolve_secrets(None, {}))
        self.assertEqual(_resolve_secrets("no placeholders", {"A": "1"}), "no placeholders")


class HttpToolSecretIntegrationTests(SimpleTestCase):
    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    @patch("apps.agents_runtime.http_tool._project_secrets")
    def test_secret_is_resolved_into_the_header_and_never_in_config(self, mock_secrets, mock_gai, mock_request):
        mock_secrets.return_value = {"TOKEN": "s3cr3t"}
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(200, "ok")
        node = _node(
            {"url": "https://api.example.com/x", "headers": {"Authorization": "Bearer {{secrets.TOKEN}}"}}
        )

        result = http_tool_node({}, node)

        # The real request carried the resolved secret...
        self.assertEqual(mock_request.call_args.kwargs["headers"]["Authorization"], "Bearer s3cr3t")
        # ...but the node's own config still holds only the placeholder.
        self.assertEqual(node.config["headers"]["Authorization"], "Bearer {{secrets.TOKEN}}")
        self.assertEqual(result["node_outputs"]["Call API"]["status_code"], 200)

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    @patch("apps.agents_runtime.http_tool._project_secrets")
    def test_undefined_secret_fails_and_makes_no_request(self, mock_secrets, mock_gai, mock_request):
        mock_secrets.return_value = {}
        mock_gai.return_value = _resolves_to("93.184.216.34")
        node = _node({"url": "https://api.example.com/x", "headers": {"Authorization": "Bearer {{secrets.TOKEN}}"}})

        result = http_tool_node({}, node)

        mock_request.assert_not_called()
        output = result["node_outputs"]["Call API"]
        self.assertEqual(output["status_code"], 0)
        self.assertIn("undefined secret", output["error"])

    @patch("apps.agents_runtime.http_tool.requests.request")
    @patch("apps.agents_runtime.http_tool.socket.getaddrinfo")
    @patch("apps.agents_runtime.http_tool._project_secrets")
    def test_secret_in_url_and_body_is_resolved(self, mock_secrets, mock_gai, mock_request):
        mock_secrets.return_value = {"KEY": "k123", "PWD": "p456"}
        mock_gai.return_value = _resolves_to("93.184.216.34")
        mock_request.return_value = _response(200, "ok")
        node = _node(
            {
                "url": "https://api.example.com/x?key={{secrets.KEY}}",
                "method": "POST",
                "body": '{"password": "{{secrets.PWD}}"}',
            }
        )

        http_tool_node({}, node)

        self.assertEqual(mock_request.call_args.args[1], "https://api.example.com/x?key=k123")
        self.assertEqual(mock_request.call_args.kwargs["data"], b'{"password": "p456"}')
