"""What a well-formed API datasource configuration looks like
(API_DATASOURCES.md).

Pure functions, no Django: the serializers call them to reject a bad
configuration at save time, and the HTTP client (step 3) reads the same
constants to act on a good one — one definition of "valid", not two.

Each validator returns a list of error messages; empty means valid.
"""

from urllib.parse import urlsplit

# --- authentication (§5.2) ------------------------------------------------

# The `auth_params` keys each auth type needs. The secret itself is never one
# of them — it lives in `ApiConnection.auth_secret_encrypted`.
AUTH_REQUIRED_PARAMS = {
    "none": (),
    "api_key": ("name", "location"),
    "bearer": (),
    "basic": ("username",),
    "oauth2_client_credentials": ("token_url", "client_id"),
    "session_login": ("login_path", "username"),
}
API_KEY_LOCATIONS = ("header", "query")

# Keys that name a secret. `auth_params` is stored and returned in clear, so a
# secret typed there by mistake would be readable by anyone who can read the
# datasource — refused, with a pointer to where it belongs.
SECRET_LIKE_KEYS = frozenset(
    {"password", "secret", "client_secret", "token", "access_token", "api_key", "apikey", "key_value"}
)

# Headers that carry credentials. `default_headers` is stored in clear too.
CREDENTIAL_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})

# --- pagination (§5.3) ------------------------------------------------------

PAGINATION_REQUIRED_PARAMS = {
    "none": (),
    "page": ("page_param", "page_size"),
    "offset": ("offset_param", "limit_param", "page_size"),
    "cursor": ("cursor_param", "cursor_path"),
    "link_header": (),
    "next_url": ("next_path",),
    "odata": (),
}
PAGINATION_OPTIONAL_PARAMS = {
    "page": ("size_param", "first_page"),
}


def validate_base_url(url, allowed_private_hosts=frozenset()):
    """https only — plain http is accepted solely for a host an operator has
    explicitly allow-listed as private (an on-premise API on a VPN), the same
    list `net_guard` honours. Credentials in the URL are refused: they belong
    in the encrypted secret."""
    errors = []
    parts = urlsplit(url or "")
    if parts.scheme not in ("https", "http") or not parts.hostname:
        return ["Enter an absolute https:// URL."]
    if parts.scheme == "http" and parts.hostname.lower() not in allowed_private_hosts:
        errors.append("Use https://. Plain http is only accepted for a host listed in DATASOURCES_ALLOWED_PRIVATE_HOSTS.")
    if parts.username or parts.password:
        errors.append("Don't put credentials in the URL — use the authentication settings.")
    if parts.fragment:
        errors.append("A base URL can't have a #fragment.")
    return errors


def validate_relative_path(path):
    """A path under `base_url`, never a way out of it: an absolute or
    protocol-relative URL would let a saved endpoint point the server at
    another host, which is exactly what the SSRF guard (§5.1) exists to
    prevent."""
    if not path:
        return []
    errors = []
    if "://" in path or path.startswith("//"):
        errors.append("Enter a path relative to the base URL, not a full URL.")
    if "{" in path or "}" in path:
        errors.append("Path parameters like {id} aren't supported yet.")
    if any(ch.isspace() or ord(ch) < 32 for ch in path):
        errors.append("A path can't contain spaces or control characters.")
    return errors


def validate_headers(headers):
    if not isinstance(headers, dict):
        return ["Headers must be an object of name → value."]
    errors = []
    for name, value in headers.items():
        if not isinstance(value, str):
            errors.append(f"Header '{name}' must have a text value.")
        if name.strip().lower() in CREDENTIAL_HEADERS:
            errors.append(f"'{name}' carries credentials — set it through the authentication settings, not as a plain header.")
    return errors


def validate_auth_params(params):
    if not isinstance(params, dict):
        return ["Authentication parameters must be an object."]
    errors = []
    for key, value in params.items():
        if key.strip().lower() in SECRET_LIKE_KEYS:
            errors.append(f"'{key}' looks like a secret — enter it in the secret field, which is encrypted and never shown again.")
        if not isinstance(value, (str, dict)):
            errors.append(f"'{key}' must be text.")
    return errors


def validate_auth(auth_type, params, has_secret):
    """Cross-field check: the parameters and the secret this auth type
    actually needs. Run on the merged state (saved values + this request's),
    so a partial update is judged on what will be stored, not on the delta."""
    if auth_type not in AUTH_REQUIRED_PARAMS:
        return [f"Unknown authentication type '{auth_type}'."]
    errors = [f"'{key}' is required for this authentication type." for key in AUTH_REQUIRED_PARAMS[auth_type] if not params.get(key)]
    if auth_type == "api_key" and params.get("location") and params["location"] not in API_KEY_LOCATIONS:
        errors.append("'location' must be 'header' or 'query'.")
    if auth_type == "oauth2_client_credentials" and params.get("token_url"):
        if urlsplit(params["token_url"]).scheme != "https":
            errors.append("'token_url' must be an https:// URL.")
    if auth_type == "session_login":
        for key in ("login_path", "logout_path"):
            errors += [f"'{key}': {message}" for message in validate_relative_path(params.get(key, ""))]
    if auth_type != "none" and not has_secret:
        errors.append("A secret is required for this authentication type.")
    return errors


def validate_ca_certificate(pem):
    if not pem:
        return []
    errors = []
    if "PRIVATE KEY" in pem:
        errors.append("This is a private key. Paste the CA's public certificate only.")
    elif "-----BEGIN CERTIFICATE-----" not in pem:
        errors.append("Paste a PEM certificate (-----BEGIN CERTIFICATE----- …).")
    return errors


def validate_pagination(pagination, is_odata):
    """`{"type": ..., ...params}`. OData always paginates the OData way —
    the server says where the next page is (§7.3)."""
    if not isinstance(pagination, dict):
        return ["Pagination must be an object with a 'type'."]
    kind = pagination.get("type")
    if kind not in PAGINATION_REQUIRED_PARAMS:
        return [f"Unknown pagination type '{kind}'."]
    if is_odata and kind != "odata":
        return ["An OData endpoint always uses OData pagination."]
    if not is_odata and kind == "odata":
        return ["OData pagination is only for OData datasources."]
    allowed = {"type", *PAGINATION_REQUIRED_PARAMS[kind], *PAGINATION_OPTIONAL_PARAMS.get(kind, ())}
    errors = [f"'{key}' is required for {kind} pagination." for key in PAGINATION_REQUIRED_PARAMS[kind] if pagination.get(key) in (None, "")]
    errors += [f"'{key}' isn't a {kind} pagination setting." for key in pagination if key not in allowed]
    if "page_size" in pagination and not (isinstance(pagination["page_size"], int) and pagination["page_size"] > 0):
        errors.append("'page_size' must be a positive whole number.")
    if "first_page" in pagination and pagination["first_page"] not in (0, 1):
        errors.append("'first_page' must be 0 or 1.")
    return errors


def validate_query_params(params):
    if not isinstance(params, dict):
        return ["Query parameters must be an object of name → value."]
    return [
        f"Query parameter '{key}' must be a single text, number or boolean value."
        for key, value in params.items()
        if not isinstance(value, (str, int, float, bool))
    ]


def validate_primary_key(fields):
    if not isinstance(fields, list) or not all(isinstance(f, str) and f.strip() for f in fields):
        return ["The primary key is a list of field names."]
    return []
