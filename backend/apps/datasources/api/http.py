"""The one HTTP client every call to a client's API goes through
(API_DATASOURCES.md).

A datasource API is a URL a user chose and the server then calls — the fourth
such path after the three `config/network.py` lists. So the rules come first,
and they apply to *every* request, the authentication ones included:

- every address the host resolves to must be public, unless the host is in
  `DATASOURCES_ALLOWED_PRIVATE_HOSTS` (same list, same meaning as `net_guard`);
- the connection goes to **the address that was just validated**, never to a
  second DNS answer — `_PinnedAdapter` connects to the IP while TLS still
  checks the certificate against the real hostname, which closes the DNS
  rebinding gap a validate-then-connect check leaves open;
- https only, plain http solely for an allow-listed host;
- redirects are followed by hand, at most `MAX_REDIRECTS`, and only within
  the same origin; an API-supplied next-page URL must stay on the API's own
  origin too — a response must never be able to steer the server elsewhere;
- no environment proxy, no implicit cookie jar: nothing is sent that this
  module didn't decide to send.

Bodies are never logged (§5.5).
"""

import json
import os
import socket
import tempfile
import time
from dataclasses import dataclass, field
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import urljoin, urlsplit, urlunsplit

import certifi
import requests
from requests.adapters import HTTPAdapter

from config.network import is_blocked_ip

from ..net_guard import allowed_private_hosts
from . import limits

_DEFAULT_PORTS = {"http": 80, "https": 443}
USER_AGENT = "SourceIQ/1.0 (datasource connector)"


class ApiRequestError(Exception):
    """An expected failure talking to an API. The message names what went
    wrong in terms the datasource's own users can act on — never a response
    body."""


class BlockedTarget(ApiRequestError):
    """The host is refused before any connection is attempted."""


def resolve_allowed(host, port):
    """The one address to connect to for `host`, or BlockedTarget. Every
    resolved address must be acceptable, not just the first — a host with
    both a public and a private record would otherwise be a coin flip."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ApiRequestError(f"Could not resolve {host}.") from exc
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise ApiRequestError(f"Could not resolve {host}.")
    if host.lower() not in allowed_private_hosts():
        for address in addresses:
            if is_blocked_ip(address):
                raise BlockedTarget(
                    f"{host} resolves to a private or reserved address ({address}), which can't be reached. "
                    "An on-premise API has to be declared by the operator in DATASOURCES_ALLOWED_PRIVATE_HOSTS."
                )
    return addresses[0]


def origin_of(url):
    parts = urlsplit(url)
    return (parts.scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(parts.scheme))


def _check_scheme(url):
    parts = urlsplit(url)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and (parts.hostname or "").lower() in allowed_private_hosts():
        return
    raise ApiRequestError(f"Refusing {parts.scheme or 'a schemeless'} URL for {parts.hostname or url} — https is required.")


class _PinnedAdapter(HTTPAdapter):
    """Resolves and validates the host itself, then connects to that exact
    address. The request is sent to the IP with the real `Host` header, and
    for https the pool is told the real hostname for SNI and certificate
    matching — so pinning costs nothing in TLS strictness."""

    def send(self, request, **kwargs):
        parts = urlsplit(request.url)
        host = parts.hostname
        address = resolve_allowed(host, parts.port or _DEFAULT_PORTS[parts.scheme])

        literal = f"[{address}]" if ":" in address else address
        host_header = f"[{host}]" if ":" in host else host
        if parts.port:
            literal, host_header = f"{literal}:{parts.port}", f"{host_header}:{parts.port}"

        # A copy, so the caller's request keeps its real URL (Session.send
        # reads it after we return).
        pinned = request.copy()
        pinned.url = urlunsplit(parts._replace(netloc=literal))
        pinned.headers["Host"] = host_header
        pinned.pinned_hostname = host
        response = super().send(pinned, **kwargs)
        response.url = request.url
        return response

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(request, verify, cert)
        hostname = getattr(request, "pinned_hostname", None)
        if hostname and host_params.get("scheme") == "https":
            pool_kwargs["server_hostname"] = hostname
            pool_kwargs["assert_hostname"] = hostname
        return host_params, pool_kwargs


@dataclass
class ApiResponse:
    url: str
    status_code: int
    headers: dict
    text: str
    links: dict = field(default_factory=dict)
    cookies: dict = field(default_factory=dict)

    def json(self):
        try:
            # NaN/Infinity are not JSON, but Python's parser accepts them and
            # some APIs send them. Read as null: they would otherwise make the
            # records unloadable further down (DuckDB's JSON reader rejects them).
            return json.loads(self.text, parse_constant=lambda _constant: None)
        except ValueError as exc:
            raise ApiRequestError("The API didn't answer with JSON.") from exc


@dataclass
class CallStats:
    """What an operation cost — the bilan §5.5 puts in `execution_log`."""

    requests: int = 0
    bytes: int = 0
    records: int = 0
    started: float = field(default_factory=time.monotonic)

    @property
    def elapsed_ms(self):
        return int((time.monotonic() - self.started) * 1000)

    def as_dict(self):
        return {"requests": self.requests, "records": self.records, "bytes": self.bytes, "elapsed_ms": self.elapsed_ms}


def _status_message(status):
    if status in (401, 403):
        return f"HTTP {status} — the API refused these credentials."
    if status == 404:
        return "HTTP 404 — nothing at this path."
    if status == 429:
        return "HTTP 429 — the API's rate limit was hit; try again later."
    return f"HTTP {status} from the API."


class ApiClient:
    """One operation against one API: authenticates on enter, cleans up
    (logout, temporary CA bundle) on exit. Not shared between operations and
    not thread-safe — a test, a preview or an introspection each open their
    own.

        with ApiClient(datasource.api_connection) as client:
            data = client.get("/orders").json()

    `connection` is an `ApiConnection` (saved or not — the ad hoc test builds
    an unsaved one)."""

    def __init__(self, connection, *, budget_seconds=None, sleep=time.sleep):
        self.connection = connection
        self.base_url = connection.base_url.rstrip("/")
        self.origin = origin_of(self.base_url)
        self.stats = CallStats()
        self._deadline = time.monotonic() + budget_seconds if budget_seconds else None
        self._sleep = sleep

        self._session = requests.Session()
        # No proxy from the environment (it would bypass pinning) and no
        # cookie jar: the only cookie ever sent is a session login's, and only
        # to the API's own origin (`_session_cookie`).
        self._session.trust_env = False
        self._session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        adapter = _PinnedAdapter(max_retries=0)
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

        self._headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(connection.default_headers or {})}
        self._params = {}
        self._basic_auth = None
        self._session_cookie = None
        self._verify = True
        self._ca_file = None

    # --- lifecycle ------------------------------------------------------------

    def __enter__(self):
        try:
            self._prepare_tls()
            self._authenticate()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *exc_info):
        try:
            self._logout()
        finally:
            self._close()

    def _prepare_tls(self):
        """A private CA is *added* to the public ones, not substituted: the
        same operation may also reach a public token endpoint (Entra ID)."""
        pem = (self.connection.ca_certificate or "").strip()
        if not pem:
            return
        with open(certifi.where(), encoding="utf-8") as public_bundle:
            bundle = public_bundle.read()
        handle = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False, encoding="utf-8")
        with handle:
            handle.write(bundle + "\n" + pem + "\n")
        self._ca_file = handle.name
        self._verify = handle.name

    def _close(self):
        self._session.close()
        if self._ca_file:
            try:
                os.unlink(self._ca_file)
            except OSError:
                pass
            self._ca_file = None

    # --- authentication (§5.2) -------------------------------------------------

    def _authenticate(self):
        kind = self.connection.auth_type
        params = self.connection.auth_params or {}
        secret = self.connection.auth_secret_encrypted or ""
        if kind == "api_key":
            if params.get("location") == "query":
                self._params[params["name"]] = secret
            else:
                self._headers[params["name"]] = secret
        elif kind == "bearer":
            self._headers["Authorization"] = f"Bearer {secret}"
        elif kind == "basic":
            self._basic_auth = (params.get("username", ""), secret)
        elif kind == "oauth2_client_credentials":
            self._headers["Authorization"] = f"Bearer {self._fetch_token(params, secret)}"
        elif kind == "session_login":
            self._login(params, secret)

    def _fetch_token(self, params, secret):
        data = {"grant_type": "client_credentials", "client_id": params["client_id"], "client_secret": secret}
        if params.get("scope"):
            data["scope"] = params["scope"]
        # Its own origin, its own headers: none of the API's headers (or its
        # key) travel to the token endpoint.
        response = self._send(
            "POST", params["token_url"], data=data, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            api=False, what="the token endpoint",
        )
        payload = response.json()
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not token:
            raise ApiRequestError("The token endpoint answered without an access_token.")
        return token

    def _login(self, params, secret):
        """SAP B1 Service Layer's shape by default (`UserName`/`Password`,
        plus e.g. `{"CompanyDB": ...}` in `extra_body`); the field names are
        configurable for other session APIs."""
        body = dict(params.get("extra_body") or {})
        body[params.get("username_field", "UserName")] = params.get("username", "")
        body[params.get("password_field", "Password")] = secret
        response = self._send("POST", self.url_for(params["login_path"]), json_body=body, what="the login endpoint")
        if not response.cookies:
            raise ApiRequestError("The login endpoint answered without a session cookie.")
        self._session_cookie = "; ".join(f"{name}={value}" for name, value in response.cookies.items())

    def _logout(self):
        params = self.connection.auth_params or {}
        if self._session_cookie and params.get("logout_path"):
            try:
                self._send("POST", self.url_for(params["logout_path"]), what="the logout endpoint")
            except ApiRequestError:
                pass  # best effort: the server expires the session anyway
        self._session_cookie = None

    # --- requests --------------------------------------------------------------

    def url_for(self, path_or_url):
        """A path under `base_url`, or an absolute URL — which must then be on
        the API's own origin (a next-page link, a redirect)."""
        if not path_or_url:
            return self.base_url
        if "://" in path_or_url:
            if origin_of(path_or_url) != self.origin:
                raise ApiRequestError("The API pointed to a URL outside its own origin, which is never followed.")
            return path_or_url
        return f"{self.base_url}/{path_or_url.lstrip('/')}"

    def get(self, path_or_url, *, params=None, headers=None):
        return self._send("GET", self.url_for(path_or_url), params=params, headers=headers)

    def _send(self, method, url, *, params=None, data=None, json_body=None, headers=None, api=True, what="the API"):
        """`api=True`: a request to the API itself — carries the API's
        headers, auth and session cookie, and may only reach the API's origin.
        `api=False`: a token request, sent bare to its own origin."""
        if api:
            merged_headers = {**self._headers, **(headers or {})}
            merged_params = {**self._params, **(params or {})}
            if self._session_cookie:
                merged_headers["Cookie"] = self._session_cookie
        else:
            merged_headers, merged_params = dict(headers or {}), dict(params or {})
        own_origin = self.origin if api else origin_of(url)

        retried = False
        redirects = 0
        while True:
            _check_scheme(url)
            response = self._raw_request(method, url, merged_params, data, json_body, merged_headers, api, what)

            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                response.close()
                redirects += 1
                if not location or redirects > limits.MAX_REDIRECTS:
                    raise ApiRequestError(f"{what.capitalize()} redirected too many times, or without saying where to.")
                url = urljoin(url, location)
                if origin_of(url) != own_origin:
                    raise ApiRequestError(f"{what.capitalize()} redirected to another host, which is never followed.")
                # The Location carries its own query; only an API key sent as
                # a query parameter has to ride along again.
                merged_params = dict(self._params) if api else {}
                continue

            if response.status_code in (429, 503) and not retried:
                wait = _retry_after_seconds(response.headers.get("Retry-After"))
                if wait is not None and wait <= limits.MAX_RETRY_AFTER_SECONDS:
                    response.close()
                    retried = True
                    self._sleep(wait)
                    continue

            text = self._read_body(response, what)
            if response.status_code >= 400:
                raise ApiRequestError(_status_message(response.status_code))
            return ApiResponse(
                url=url,
                status_code=response.status_code,
                headers=dict(response.headers),
                text=text,
                links=response.links,
                cookies=response.cookies.get_dict(),
            )

    def _raw_request(self, method, url, params, data, json_body, headers, api, what):
        timeout = limits.REQUEST_TIMEOUT_SECONDS
        if self._deadline is not None:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise ApiRequestError(f"The time budget ran out waiting for {what}.")
            timeout = min(timeout, remaining)
        host = urlsplit(url).hostname
        try:
            response = self._session.request(
                method,
                url,
                params=params or None,
                data=data,
                json=json_body,
                headers=headers,
                auth=self._basic_auth if api else None,
                timeout=timeout,
                verify=self._verify,
                allow_redirects=False,
                stream=True,
            )
        except requests.exceptions.SSLError as exc:
            raise ApiRequestError(
                f"TLS certificate verification failed for {host}. If this API uses an internal certificate "
                "authority, add its certificate to the connection."
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ApiRequestError(f"{what.capitalize()} ({host}) didn't answer in time.") from exc
        except requests.exceptions.RequestException as exc:
            raise ApiRequestError(f"Could not connect to {host}.") from exc
        self.stats.requests += 1
        return response

    def _read_body(self, response, what):
        chunks, size = [], 0
        try:
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > limits.MAX_PAGE_BYTES:
                    raise ApiRequestError(
                        f"A response from {what} is larger than the {limits.MAX_PAGE_BYTES // (1024 * 1024)} MB limit."
                    )
                if self.stats.bytes + size > limits.MAX_TOTAL_BYTES:
                    raise ApiRequestError(
                        f"This operation read more than the {limits.MAX_TOTAL_BYTES // (1024 * 1024)} MB limit."
                    )
                chunks.append(chunk)
        except requests.exceptions.RequestException as exc:
            raise ApiRequestError(f"The connection to {what} broke while reading its answer.") from exc
        finally:
            response.close()
        self.stats.bytes += size
        body = b"".join(chunks)
        return body.decode(_charset(response.headers.get("Content-Type")), errors="replace")


def _charset(content_type):
    """The declared charset, else UTF-8 — JSON is UTF-8 by definition, and
    requests' own fallback (ISO-8859-1 for any text/*) would garble an XML
    $metadata served without one."""
    for part in (content_type or "").split(";")[1:]:
        name, _, value = part.strip().partition("=")
        if name.lower() == "charset" and value:
            charset = value.strip('"')
            try:
                "".encode(charset)
                return charset
            except LookupError:
                break
    return "utf-8"


def _retry_after_seconds(value):
    """Only the delta-seconds form; an HTTP-date is treated as "too long" —
    an interactive request doesn't wait on a date anyway."""
    try:
        seconds = int((value or "").strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None
