"""Host validation for datasource connections.

It runs on the ad hoc connection test and whenever a saved datasource's host
or port is set or changed (`DataSourceSerializer`). `/datasources/test-connection/`
takes a host, a port and credentials that belong to nothing yet, and opens a
TCP connection to them. Without this check
it is a port scanner: any account could walk the internal network one
`ok: false` at a time and learn, from the timing and the error text, what
listens where — including this app's own PostgreSQL and Redis
(`docs/SECURITY_REVIEW.md` C-04 and S-04).

The predicate itself is shared with the two HTTP fetch paths
(`config/network.py`); resolution stays here so this module's tests can patch
`socket.getaddrinfo` in its own namespace.

**On-premises databases.** A real client database can legitimately sit on a
private address reachable from the server (VPN, LAN, peered VNet). Blocking
those outright would be a check that breaks the product, so
`DATASOURCES_ALLOWED_PRIVATE_HOSTS` names the hosts allowed to resolve
privately — empty by default, so nothing is reachable until someone
deliberately says so, and each entry is a decision on the record rather than a
hole for every host at once.
"""

import socket

from django.conf import settings

from config.network import is_blocked_ip


class BlockedTarget(Exception):
    """The host is refused before any connection is attempted."""


def allowed_private_hosts():
    raw = getattr(settings, "DATASOURCES_ALLOWED_PRIVATE_HOSTS", "") or ""
    return {entry.strip().lower() for entry in raw.split(",") if entry.strip()}


def validate_target_host(host, port=None):
    """Raises BlockedTarget unless `host` resolves only to public addresses,
    or is explicitly allowlisted."""
    hostname = (host or "").strip()
    if not hostname:
        raise BlockedTarget("A host is required.")

    if hostname.lower() in allowed_private_hosts():
        return

    try:
        resolved = socket.getaddrinfo(hostname, port or None)
    except OSError as exc:
        raise BlockedTarget(f"Could not resolve {hostname}.") from exc

    addresses = {entry[4][0] for entry in resolved}
    if not addresses:
        raise BlockedTarget(f"Could not resolve {hostname}.")

    # Every resolved address, not just the first: a name with both a public
    # and a private record would otherwise be a coin flip.
    for address in addresses:
        if is_blocked_ip(address):
            raise BlockedTarget(
                f"{hostname} resolves to a private or reserved address, which this endpoint won't connect to. "
                "If this is an on-premises database, add its host to DATASOURCES_ALLOWED_PRIVATE_HOSTS."
            )
