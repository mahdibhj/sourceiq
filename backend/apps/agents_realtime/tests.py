"""The per-session WebSocket consumer's connect/auth/group
contract, proven with an in-memory channel layer + `WebsocketCommunicator`
(no real Redis needed for the consumer's own logic).

`TransactionTestCase` — the consumer's membership check runs on its own async
DB connection (`database_sync_to_async`), independent of the test's; the data
must be really committed for that connection to see it (same reasoning as the
LangGraph checkpointer tests in `apps.agents_runtime`).
"""

from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from apps.agents_workspace.models import AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project
from apps.projects.models import UserProjectRole

from .auth import _token_from_scope
from .consumers import session_group_name
from .routing import websocket_urlpatterns

User = get_user_model()

IN_MEMORY_LAYER = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


@override_settings(CHANNEL_LAYERS=IN_MEMORY_LAYER)
class AgentSessionConsumerTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        _, self.member, self.project = make_project("rt")
        self.workflow = make_agent_workflow(self.project, name="RT agent")
        self.datasource = make_datasource(self.project, self.member)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.member
        )
        # A user with no role on this project.
        self.outsider = User.objects.create_user(username="outsider", email="out@example.com", password="pw123456789")

    def _communicator(self, user):
        # Bypasses JWTAuthMiddleware (tested separately) — sets scope["user"]
        # directly, while URLRouter still populates url_route kwargs.
        communicator = WebsocketCommunicator(
            URLRouter(websocket_urlpatterns), f"/ws/agents-workspace/sessions/{self.session.id}/"
        )
        communicator.scope["user"] = user
        return communicator

    async def test_member_connects_and_pings(self):
        communicator = self._communicator(self.member)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await communicator.send_json_to({"type": "ping"})
        reply = await communicator.receive_json_from()
        self.assertEqual(reply, {"type": "pong"})
        await communicator.disconnect()

    async def test_unauthenticated_is_rejected(self):
        from django.contrib.auth.models import AnonymousUser

        communicator = self._communicator(AnonymousUser())
        connected, code = await communicator.connect()
        self.assertFalse(connected)
        self.assertEqual(code, 4401)

    async def test_non_member_is_rejected(self):
        communicator = self._communicator(self.outsider)
        connected, code = await communicator.connect()
        self.assertFalse(connected)
        self.assertEqual(code, 4403)

    async def test_a_group_broadcast_reaches_a_connected_member(self):
        from channels.layers import get_channel_layer

        communicator = self._communicator(self.member)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            session_group_name(self.session.id),
            {"type": "run_event", "event": {"type": "node_started", "run_id": 7, "node_label": "Ask"}},
        )
        received = await communicator.receive_json_from()
        self.assertEqual(received, {"type": "node_started", "run_id": 7, "node_label": "Ask"})
        await communicator.disconnect()

    async def test_resume_message_dispatches_the_resume_task_for_this_sessions_run(self):
        from unittest.mock import patch

        from asgiref.sync import sync_to_async

        from apps.agents_runtime.models import WorkflowRun

        run = await sync_to_async(WorkflowRun.objects.create)(
            workflow=self.workflow, session=self.session, status=WorkflowRun.Status.PAUSED
        )
        communicator = self._communicator(self.member)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        with patch("apps.agents_realtime.tasks.resume_workflow_task.delay") as delay:
            await communicator.send_json_to({"type": "resume", "run_id": run.id, "payload": {"decision": "approve"}})
            # give the consumer's receive a beat to process + dispatch
            await communicator.send_json_to({"type": "ping"})
            await communicator.receive_json_from()
        delay.assert_called_once_with(run.id, {"decision": "approve"})
        await communicator.disconnect()

    async def test_resume_message_for_another_sessions_run_is_ignored(self):
        from unittest.mock import patch

        from asgiref.sync import sync_to_async

        from apps.agents_runtime.models import WorkflowRun

        other_session = await sync_to_async(AgentChatSession.objects.create)(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.member
        )
        other_run = await sync_to_async(WorkflowRun.objects.create)(
            workflow=self.workflow, session=other_session, status=WorkflowRun.Status.PAUSED
        )
        communicator = self._communicator(self.member)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        with patch("apps.agents_realtime.tasks.resume_workflow_task.delay") as delay:
            await communicator.send_json_to({"type": "resume", "run_id": other_run.id, "payload": {"decision": "approve"}})
            await communicator.send_json_to({"type": "ping"})
            await communicator.receive_json_from()
        delay.assert_not_called()
        await communicator.disconnect()


class TokenFromScopeTests(SimpleTestCase):
    # Pure function, no DB — SimpleTestCase, never a bare TransactionTestCase
    # (which, without serialized_rollback, flushes the DB and corrupts the
    # serialized_rollback classes that run after it, causing a
    # django_content_type duplicate-key failure).
    def test_extracts_token_query_param(self):
        self.assertEqual(_token_from_scope({"query_string": b"token=abc.def.ghi"}), "abc.def.ghi")

    def test_missing_token_is_none(self):
        self.assertIsNone(_token_from_scope({"query_string": b""}))
        self.assertIsNone(_token_from_scope({"query_string": b"other=1"}))
        self.assertIsNone(_token_from_scope({}))

    def test_extracts_token_from_access_cookie(self):
        # The real browser path: same-origin handshake sends the
        # httpOnly access_token cookie in the Cookie header.
        scope = {"headers": [(b"cookie", b"access_token=abc.def.ghi; other=1")]}
        self.assertEqual(_token_from_scope(scope), "abc.def.ghi")

    def test_cookie_takes_precedence_over_query_param(self):
        scope = {
            "headers": [(b"cookie", b"access_token=from.cookie")],
            "query_string": b"token=from.query",
        }
        self.assertEqual(_token_from_scope(scope), "from.cookie")

    def test_query_param_used_when_no_access_cookie(self):
        scope = {
            "headers": [(b"cookie", b"other=1")],
            "query_string": b"token=from.query",
        }
        self.assertEqual(_token_from_scope(scope), "from.query")


@override_settings(CHANNEL_LAYERS=IN_MEMORY_LAYER)
class JWTAuthMiddlewareEndToEndTests(TransactionTestCase):
    """Proves the *real* auth path — a `?token=<access>` query param validated
    by `JWTAuthMiddleware` into `scope["user"]`, exactly as a browser would
    open the socket — not just the manual-scope shortcut the consumer tests
    use."""

    serialized_rollback = True

    def setUp(self):
        _, self.member, self.project = make_project("rtjwt")
        self.workflow = make_agent_workflow(self.project, name="RT JWT agent")
        self.datasource = make_datasource(self.project, self.member)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.member
        )

    def _app(self):
        from apps.agents_realtime.auth import JWTAuthMiddleware

        return JWTAuthMiddleware(URLRouter(websocket_urlpatterns))

    async def test_valid_access_token_authenticates_and_connects(self):
        from rest_framework_simplejwt.tokens import AccessToken

        token = str(AccessToken.for_user(self.member))
        communicator = WebsocketCommunicator(
            self._app(), f"/ws/agents-workspace/sessions/{self.session.id}/?token={token}"
        )
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await communicator.disconnect()

    async def test_garbage_token_is_treated_as_anonymous_and_rejected(self):
        communicator = WebsocketCommunicator(
            self._app(), f"/ws/agents-workspace/sessions/{self.session.id}/?token=not-a-real-jwt"
        )
        connected, code = await communicator.connect()
        self.assertFalse(connected)
        self.assertEqual(code, 4401)

    async def test_access_token_cookie_authenticates_and_connects(self):
        # The real browser path: no ?token= in the URL — the access
        # token rides the same-origin handshake's Cookie header instead.
        from rest_framework_simplejwt.tokens import AccessToken

        token = str(AccessToken.for_user(self.member))
        communicator = WebsocketCommunicator(
            self._app(),
            f"/ws/agents-workspace/sessions/{self.session.id}/",
            headers=[(b"cookie", f"access_token={token}".encode())],
        )
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await communicator.disconnect()
