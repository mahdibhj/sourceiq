"""Deployment settings.

`development.py` is the local-machine profile (DEBUG, `ALLOWED_HOSTS = ["*"]`,
CORS open); this module is the one a deployment must run under, and it refuses
to start on the two configurations that silently make the rest of the security
model pointless: no `ALLOWED_HOSTS`, and CORS left open to any origin
(docs/SECURITY_REVIEW.md C-02, S-18).

TLS terminates at the reverse proxy (Traefik), not here, so Django only ever
sees plain HTTP on its own socket — `SECURE_PROXY_SSL_HEADER` is what lets it
know the browser hop was HTTPS. Without it, `SECURE_SSL_REDIRECT` sees an
"insecure" request it has itself just redirected, and loops forever.
"""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import FRONTEND_URL, REST_FRAMEWORK, env
from .validation import validate_throttle_rates

DEBUG = False

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS is empty. With DEBUG off, Django would answer nothing at all — set it to the "
        "domain(s) this deployment serves, comma-separated."
    )

# The BFF calls the API at http://backend:8000 (BACKEND_INTERNAL_URL): that
# Host must be accepted too, or every server-side call fails as DisallowedHost.
for _internal_host in env.list("INTERNAL_API_HOSTS", default=["backend"]):
    if _internal_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_internal_host)

# The API_THROTTLE_* overrides exist for the e2e stack. In a deployment, a
# rate that is malformed (every request would fail) or far looser than the
# defaults (bruteforce bounds lifted) is refused at startup.
validate_throttle_rates(REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"])

if FRONTEND_URL == "*":
    raise ImproperlyConfigured(
        "FRONTEND_URL is '*', which allows any origin to call this API with credentials. Set it to the "
        "deployment's own frontend origin(s), comma-separated."
    )

# The proxy hop. Only safe because that proxy is the sole ingress and sets the
# header itself — an app reachable directly would let a client forge it.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Toggleable for exactly one situation: a deployment where TLS is not yet
# terminated (docs/SECURITY_REVIEW.md C-09). Leaving it on there produces a redirect loop, so
# the honest move is to turn it off deliberately rather than discover it in
# production.
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
# The BFF's server-side calls reach the API inside the compose network, over
# plain HTTP, with no X-Forwarded-Proto: redirecting them to https://backend
# would break every call. The browser never reaches /api/ directly (Traefik
# routes only /ws to the backend), so nothing user-facing is exempted.
SECURE_REDIRECT_EXEMPT = [r"^api/"]

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in FRONTEND_URL.split(",") if origin.strip()]

# One year — the value browsers require for preload lists. Deliberately not
# ramped up gradually: there is no legacy HTTP traffic a long max-age could
# strand here.
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
