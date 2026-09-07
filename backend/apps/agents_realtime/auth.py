"""WebSocket JWT auth (real-time layer, see `docs/AGENTS_ENGINE.md`).

The REST API authenticates via a `Bearer` header (`SIMPLE_JWT`), but a browser
`WebSocket` can't set custom headers. The access token is therefore accepted
two ways, and validated here into `scope["user"]` exactly the way
`JWTAuthentication` does for HTTP (same token, same signing key, same blacklist
checks — no second auth system, just a different transport for the same
credential):

1. **The `access_token` cookie** (the real browser path). When the app is
   served single-origin behind Traefik, the `/ws/…` handshake is same-origin
   with the page, so the browser sends its httpOnly `access_token` cookie
   automatically. The cookie is unreadable by page JS (that was the whole point
   of it being httpOnly), so this is the *only* way a real browser can present
   the token to the socket — it never has to put it in a URL.
2. **A `?token=<jwt>` query param** — used by `WebsocketCommunicator` tests
   and by any non-browser client that can't set the cookie.

The cookie is checked first (the browser default); the query param is the
fallback. An invalid/absent token yields `AnonymousUser` rather than rejecting
the connection outright: the consumer itself decides what an unauthenticated
socket may do (it closes it), keeping this middleware a pure authentication
step, never an authorization one.
"""

from http.cookies import SimpleCookie

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError


@database_sync_to_async
def _user_from_token(raw_token: str):
    auth = JWTAuthentication()
    try:
        validated = auth.get_validated_token(raw_token)
        return auth.get_user(validated)
    except (InvalidToken, TokenError):
        return AnonymousUser()


ACCESS_COOKIE = "access_token"  # mirrors the frontend's tokens.ts ACCESS_COOKIE


def _token_from_cookie(scope) -> "str | None":
    # The handshake's `Cookie` header lives in scope["headers"] as a list of
    # (name, value) byte tuples (ASGI). Same-origin (Traefik), the browser
    # sends the httpOnly access_token cookie here automatically.
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            jar = SimpleCookie()
            jar.load(value.decode("latin-1"))
            morsel = jar.get(ACCESS_COOKIE)
            return morsel.value or None if morsel else None
    return None


def _token_from_query(scope) -> "str | None":
    query_string = (scope.get("query_string") or b"").decode()
    for pair in query_string.split("&"):
        if pair.startswith("token="):
            return pair[len("token="):] or None
    return None


def _token_from_scope(scope) -> "str | None":
    # Cookie first (the real browser path), query param as the fallback for
    # non-browser clients and tests.
    return _token_from_cookie(scope) or _token_from_query(scope)


class JWTAuthMiddleware(BaseMiddleware):
    """Populates `scope["user"]` from the `access_token` cookie (or a `?token=`
    query-param fallback), mirroring `JWTAuthentication` for the WebSocket
    transport."""

    async def __call__(self, scope, receive, send):
        raw_token = _token_from_scope(scope)
        scope["user"] = await _user_from_token(raw_token) if raw_token else AnonymousUser()
        return await super().__call__(scope, receive, send)
