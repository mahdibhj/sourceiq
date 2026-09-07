"""WebSocket URL routing (see `docs/AGENTS_ENGINE.md`) — mirrors
`config/urls.py`'s role for HTTP, kept in the app rather than in `config` so
`config/asgi.py` stays feature-agnostic."""

from django.urls import re_path

from .consumers import AgentSessionConsumer

websocket_urlpatterns = [
    re_path(r"^ws/agents-workspace/sessions/(?P<session_id>\d+)/$", AgentSessionConsumer.as_asgi()),
]
