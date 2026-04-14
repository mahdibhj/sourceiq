"""Named throttle scopes for the unauthenticated auth endpoints.

Both subclass `AnonRateThrottle` rather than `ScopedRateThrottle` so they key
on the client IP: the caller of `/auth/login/` has, by definition, no identity
yet, and a scope keyed on "no user" would be one shared bucket for the whole
internet (docs/SECURITY_REVIEW.md S-14).

Rates live in `DEFAULT_THROTTLE_RATES` (base.py), not here, so they can be
tuned without a code change.
"""

from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle


class LoginRateThrottle(AnonRateThrottle):
    """Bounds password bruteforce against `/auth/login/`, per client IP.

    The IP is the browser's only because the BFF forwards `X-Forwarded-For`
    and `REST_FRAMEWORK["NUM_PROXIES"]` says how many hops to trust; without
    both, every login arrives from the frontend container and this is one
    bucket for every user of the instance."""

    scope = "login"


class LoginAccountRateThrottle(SimpleRateThrottle):
    """Bounds password bruteforce against one account, whatever the IP —
    the limit a botnet or a spoofed forwarding header can't spread out."""

    scope = "login_account"

    def get_cache_key(self, request, view):
        username = request.data.get("username") if hasattr(request, "data") else None
        if not isinstance(username, str) or not username.strip():
            return None
        return self.cache_format % {"scope": self.scope, "ident": username.strip().lower()[:150]}


class RegisterRateThrottle(AnonRateThrottle):
    """Bounds mass account creation against `/auth/register/`."""

    scope = "register"
