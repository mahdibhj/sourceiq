"""Fetching a user-supplied URL — server-side, which makes it a security
boundary before it's a feature (DATASOURCE_KNOWLEDGE.md).

Without these checks the app is an open proxy into its own network: a user
could point it at `http://169.254.169.254/` (cloud metadata) or at
`http://postgres:5432/` and read the response back out of `extracted_text`.
So: http/https only, every resolved IP checked against the private/loopback/
link-local/reserved ranges, and *every redirect hop re-validated* — a public
hostname that 302s to an internal one is the classic bypass.

Deliberately not a crawler. One URL is one page; links are never followed.
"""

import socket
from urllib.parse import urlparse

import requests

from config.network import is_blocked_ip

TIMEOUT_SECONDS = 15
MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
USER_AGENT = "SourceIQ/1.0 (documentation ingestion)"

_ALLOWED_SCHEMES = ("http", "https")


class FetchFailed(Exception):
    pass


def validate_url(url):
    """Raises FetchFailed if the URL is malformed, uses a non-HTTP scheme, or
    resolves to any address we refuse to reach."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise FetchFailed("Only http:// and https:// URLs can be ingested.")
    if not parsed.hostname:
        raise FetchFailed("This URL has no host.")

    try:
        resolved = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise FetchFailed(f"Could not resolve {parsed.hostname}: {exc}") from exc

    # Every resolved address must be acceptable, not just the first — a
    # hostname with both a public and a private A record would otherwise be a
    # coin flip on which one requests picks.
    for entry in resolved:
        ip = entry[4][0]
        if is_blocked_ip(ip):
            raise FetchFailed(
                f"{parsed.hostname} resolves to a private or reserved address ({ip}), which can't be fetched."
            )
    return parsed


def fetch_url(url):
    """Returns (final_url, content_type_header, body_text). Follows a bounded
    number of redirects, validating each hop."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        validate_url(current)
        try:
            response = requests.get(
                current,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
                stream=True,
                headers={"User-Agent": USER_AGENT},
            )
        except requests.RequestException as exc:
            raise FetchFailed(f"Could not fetch this URL: {exc}") from exc

        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise FetchFailed("This URL redirected without saying where to.")
            current = requests.compat.urljoin(current, location)
            continue

        if response.status_code >= 400:
            response.close()
            raise FetchFailed(f"This URL returned HTTP {response.status_code}.")

        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=8192):
            total += len(chunk)
            if total > MAX_BYTES:
                response.close()
                raise FetchFailed(f"This page is larger than the {MAX_BYTES // (1024 * 1024)} MB limit.")
            chunks.append(chunk)
        response.close()

        body = b"".join(chunks)
        encoding = response.encoding or "utf-8"
        try:
            text = body.decode(encoding, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        return current, content_type, text

    raise FetchFailed("This URL redirected too many times.")
