"""One definition of "an address this application refuses to reach".

Four code paths let a user choose a host the server then connects to: URL
ingestion (`apps/knowledge/fetching.py`), the agents' HTTP Tool
(`apps/agents_runtime/http_tool.py`), the ad hoc datasource connection test
(`apps/datasources/net_guard.py`), and API datasources
(`apps/datasources/api/http.py`, API_DATASOURCES.md). The first three had
their own copy of the same six-line predicate. Copies of a security check are
chances for one of them to drift, so the predicate lives here and all four
import it.

Deliberately *only* the predicate. Name resolution stays in each caller,
because that is where it belongs: the HTTP paths resolve per redirect hop and
the database path resolves once, and each module's tests patch
`socket.getaddrinfo` in its own namespace to control what a host resolves to.
Centralising resolution too would buy nothing and cost every one of those
tests.
"""

import ipaddress


def is_blocked_ip(ip_str):
    """True for any address that is not a routable public one — private,
    loopback, link-local (which includes the cloud metadata endpoint
    169.254.169.254), reserved, multicast or unspecified."""
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )
