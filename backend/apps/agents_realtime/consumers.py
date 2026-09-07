"""The per-session WebSocket consumer (real-time layer, see `docs/AGENTS_ENGINE.md`).

Connect, authenticate (`JWTAuthMiddleware` already set `scope["user"]`),
authorize (the user must be a member of the session's project — the same
`UserProjectRole` check every REST session endpoint makes), and join the
session's Channels group; run events published to that group are relayed by
the `run_event` handler.

**Group is session-scoped (`agents_session_{session_id}`), not per-run.**
Historical runs stay separately traceable, but a *live* socket only ever watches its
own session's current run; historical runs are read from the DB, never the
live channel. So the live group is session-scoped and every event payload
carries its own `run_id`, letting the client ignore a stale run's late event
rather than needing a separate group per run.
"""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from apps.agents_workspace.models import AgentChatSession
from apps.projects.models import UserProjectRole


def session_group_name(session_id) -> str:
    return f"agents_session_{session_id}"


class AgentSessionConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close(code=4401)  # unauthenticated
            return
        if not await self._user_may_watch(user, self.session_id):
            await self.close(code=4403)  # authenticated but not a member
            return

        self.group_name = session_group_name(self.session_id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group_name = getattr(self, "group_name", None)
        if group_name is not None:
            await self.channel_layer.group_discard(group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        # `ping` (keep-alive); `resume` (answer an interrupt()) — the
        # reviewer/user's decision for a paused run,
        # dispatched to Celery after authorizing that the run really belongs
        # to *this* session (the connected user is already a project member,
        # checked at connect — this stops a member of the session's project
        # from resuming some *other* session's run over this socket).
        msg_type = content.get("type")
        if msg_type == "ping":
            await self.send_json({"type": "pong"})
        elif msg_type == "resume":
            run_id = content.get("run_id")
            if run_id is not None and await self._run_belongs_to_session(run_id, self.session_id):
                from .tasks import resume_workflow_task

                resume_workflow_task.delay(run_id, content.get("payload"))

    async def run_event(self, event):
        # Group-broadcast handler (the run-event publisher fans events in via
        # `group_send(..., {"type": "run_event", "event": {...}})`). Forwards
        # the event's own payload straight to this client — the consumer never
        # shapes the event, only relays it.
        await self.send_json(event["event"])

    @staticmethod
    @database_sync_to_async
    def _user_may_watch(user, session_id) -> bool:
        session = AgentChatSession.objects.filter(pk=session_id).select_related("project").first()
        if session is None:
            return False
        return UserProjectRole.objects.filter(user=user, project=session.project).exists()

    @staticmethod
    @database_sync_to_async
    def _run_belongs_to_session(run_id, session_id) -> bool:
        from apps.agents_runtime.models import WorkflowRun

        return WorkflowRun.objects.filter(pk=run_id, session_id=session_id).exists()
