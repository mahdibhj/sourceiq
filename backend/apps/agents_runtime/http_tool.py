"""The `http_tool` node — an outbound HTTP call. Lets an agent *act* on an external API, not
just read the catalogued sources.

Security is the point here, so it's bounded up front:
  - only http/https;
  - **no private, loopback, link-local or reserved targets** — every resolved
    IP of the host is checked, blocking SSRF (an agent can't be tricked into
    hitting `169.254.169.254` cloud metadata, `localhost`, or an internal
    service);
  - an optional domain allowlist (`AGENTS_HTTP_TOOL_ALLOWED_DOMAINS`) — when
    set, the host must match one of them; when unset, any *public* host is
    allowed but private targets are still blocked;
  - a bounded timeout, and the response body truncated so it can't blow up
    state.

The result is an `HttpToolOutput`; a failure (blocked/bad URL, timeout, non-2xx)
is a bounded `error` on that output, so on_success/on_failure routing works.
"""

import json
import re
import socket
from urllib.parse import urlparse

import requests
from django.conf import settings

from config.network import is_blocked_ip

from .state import AgentRunState, HttpToolOutput

_MAX_BODY_CHARS = 20_000
_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}

# `{{secrets.NAME}}` (optional inner whitespace) — the placeholder an HTTP Tool
# uses in its url/headers/body instead of a hard-coded credential. NAME matches
# WorkflowSecret.name's own charset.
_SECRET_PATTERN = re.compile(r"\{\{\s*secrets\.([A-Za-z0-9_-]+)\s*\}\}")


class HttpToolError(Exception):
    """A caught, expected HTTP-tool failure (bad/blocked URL, timeout, non-2xx)
    — surfaced as the node's `error`, never a crash."""


class SecretResolutionError(HttpToolError):
    """A `{{secrets.NAME}}` placeholder referenced a secret this project doesn't
    define — surfaced as the node's `error`, and the request is NOT made (so a
    literal `{{secrets.X}}` is never sent to an external API)."""


def _project_secrets(project_id):
    """name -> decrypted value for a project's secrets. Iterates model instances
    (not `.values_list`) so `EncryptedTextField.from_db_value` decrypts each —
    a handful of secrets per project, never a hot path."""
    from apps.agents_studio.models import WorkflowSecret

    return {s.name: s.value_encrypted for s in WorkflowSecret.objects.filter(project_id=project_id)}


def _resolve_secrets(text, secrets):
    """Replace every `{{secrets.NAME}}` in `text` with its value. An unknown
    NAME raises SecretResolutionError — never left as a literal placeholder, and
    never silently blanked (a missing credential should fail loudly, not send an
    unauthenticated request that looks like it worked). Non-string input is
    returned unchanged."""
    if not isinstance(text, str) or "{{" not in text:
        return text

    def sub(match):
        name = match.group(1)
        if name not in secrets:
            raise SecretResolutionError(f"HTTP Tool references an undefined secret {name!r}.")
        return secrets[name]

    return _SECRET_PATTERN.sub(sub, text)


def _allowed_domains():
    raw = getattr(settings, "AGENTS_HTTP_TOOL_ALLOWED_DOMAINS", "") or ""
    return [d.strip().lower() for d in raw.split(",") if d.strip()]


def _resolve_ips(host):
    return {info[4][0] for info in socket.getaddrinfo(host, None)}


def _validate_url(url):
    """Raises HttpToolError unless the URL is safe to fetch — http/https, an
    allowed domain (when a list is configured), and resolving only to public
    IPs. Returns the parsed host."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HttpToolError("URL must be an http(s) URL with a host.")
    host = parsed.hostname.lower()

    allowed = _allowed_domains()
    if allowed and not any(host == d or host.endswith("." + d) for d in allowed):
        raise HttpToolError(f"Host {host!r} isn't in the allowed domains for HTTP Tool calls.")

    try:
        ips = _resolve_ips(host)
    except OSError as exc:
        raise HttpToolError(f"Couldn't resolve host {host!r}: {exc}") from exc
    if not ips:
        raise HttpToolError(f"Couldn't resolve host {host!r}.")
    for ip in ips:
        if is_blocked_ip(ip):
            raise HttpToolError(f"Host {host!r} resolves to a private/internal address — blocked.")
    return host


def _extract(body_text, response_path):
    """When `response_path` (a single top-level JSON key) is set, return that
    key's value from a JSON response; otherwise the raw text. A missing key or
    non-JSON body falls back to the raw text — never an error, same graceful
    posture as a dangling reference elsewhere."""
    if not response_path:
        return body_text
    try:
        data = json.loads(body_text)
    except (ValueError, TypeError):
        return body_text
    if isinstance(data, dict) and response_path in data:
        value = data[response_path]
        return value if isinstance(value, str) else json.dumps(value)
    return body_text


def http_tool_node(state: AgentRunState, node) -> dict:
    config = node.config or {}
    label = node.label

    def fail(message):
        return {"node_outputs": {label: HttpToolOutput(kind="http_tool", status_code=0, body="", error=message)}}

    url = (config.get("url") or "").strip()
    if not url:
        return fail("No URL configured for this HTTP Tool.")
    method = (config.get("method") or "GET").upper()
    if method not in _ALLOWED_METHODS:
        return fail(f"Unsupported method {method!r}.")

    headers = config.get("headers") if isinstance(config.get("headers"), dict) else {}
    body = config.get("body")

    # Resolve `{{secrets.NAME}}` against this project's secret store *before*
    # validating/sending — the real credential lives only in the encrypted table,
    # never in the node's config. An undefined secret fails here (no request).
    secrets = _project_secrets(node.workflow.project_id)
    try:
        url = _resolve_secrets(url, secrets)
        headers = {k: _resolve_secrets(v, secrets) for k, v in headers.items()}
        body = _resolve_secrets(body, secrets)
    except SecretResolutionError as exc:
        return fail(str(exc))

    # SSRF validation runs on the *resolved* URL (a secret could carry a host).
    try:
        _validate_url(url)
    except HttpToolError as exc:
        return fail(str(exc))

    try:
        timeout = min(_MAX_TIMEOUT, max(1, int(config.get("timeout") or _DEFAULT_TIMEOUT)))
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT

    try:
        response = requests.request(
            method,
            url,
            headers={str(k): str(v) for k, v in headers.items()},
            data=body.encode("utf-8") if isinstance(body, str) and body else None,
            timeout=timeout,
            allow_redirects=False,  # a redirect could point at a blocked target
        )
    except requests.RequestException as exc:
        return fail(f"Request failed: {exc}")

    text = (response.text or "")[:_MAX_BODY_CHARS]
    extracted = _extract(text, config.get("response_path"))
    error = "" if response.ok else f"HTTP {response.status_code}"
    return {
        "node_outputs": {
            label: HttpToolOutput(kind="http_tool", status_code=response.status_code, body=extracted, error=error)
        }
    }
