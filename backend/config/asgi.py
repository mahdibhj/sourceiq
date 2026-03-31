"""ASGI config (real-time layer, see `docs/AGENTS_ENGINE.md`).

Serves the entire HTTP app (`get_asgi_application()` — the same Django stack
the WSGI entrypoint serves) *plus* a WebSocket branch for
the real-time layer. Deliberately thin: all routing lives in
`apps.agents_realtime.routing`, all auth in `apps.agents_realtime.auth`, so
this file never grows a per-feature concern.

Run with `gunicorn config.asgi:application -k uvicorn.workers.UvicornWorker`
— gunicorn as the process manager, with an ASGI worker class.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")

# The Django HTTP application must be built before importing anything that
# touches models/consumers (Channels' own documented ordering requirement).
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402

from apps.agents_realtime.auth import JWTAuthMiddleware  # noqa: E402
from apps.agents_realtime.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        # The socket authenticates with the browser's cookie, so a page on
        # another origin opening it would ride the user's session (cross-site
        # WebSocket hijacking): the handshake's Origin must be one of
        # ALLOWED_HOSTS — the app's own domain in production.
        "websocket": AllowedHostsOriginValidator(JWTAuthMiddleware(URLRouter(websocket_urlpatterns))),
    }
)
