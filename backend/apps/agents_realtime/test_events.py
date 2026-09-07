"""A real workflow run streams its events to a connected
WebSocket member, end to end (the engine publishes, the consumer relays, a
`WebsocketCommunicator` receives), not just a hand-fired `group_send`.

`run_workflow` publishes via `async_to_sync(group_send)`, which is only legal
from a thread with no running event loop — so the async test runs it through
`sync_to_async(...)` (a threadpool thread), exactly as a real Celery worker
thread would. In-memory channel layer (shared process-global) so no Redis is
needed for the delivery itself.
"""

from asgiref.sync import sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.test import TransactionTestCase, override_settings

from apps.agents_runtime.compiler import run_workflow
from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project

from .routing import websocket_urlpatterns

IN_MEMORY_LAYER = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


@override_settings(CHANNEL_LAYERS=IN_MEMORY_LAYER)
class RunEventBroadcastTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        _, self.member, self.project = make_project("rtev")
        self.workflow = make_agent_workflow(self.project, name="RT events agent")
        self.datasource = make_datasource(self.project, self.member)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.member
        )
        self.prompt = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        # A Variable node so the run does real work with no LLM call — the
        # events (not the node's output) are what this test is about.
        self.var = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Var",
            config={"input_type": "manual_entry"},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt, target_node=self.var, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        self.message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")

    async def _connected_member(self):
        communicator = WebsocketCommunicator(
            URLRouter(websocket_urlpatterns), f"/ws/agents-workspace/sessions/{self.session.id}/"
        )
        communicator.scope["user"] = self.member
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        return communicator

    async def test_a_real_run_streams_run_and_node_events_in_order(self):
        communicator = await self._connected_member()
        run, _ = await sync_to_async(run_workflow)(self.workflow, self.session, self.message.id)

        # Prompt -> Var: run_started, then node_started/finished for each of
        # the two nodes, then run_completed = 6 events, in that order.
        events = [await communicator.receive_json_from(timeout=2) for _ in range(6)]
        await communicator.disconnect()

        self.assertEqual(events[0]["type"], "run_started")
        self.assertEqual(events[-1]["type"], "run_completed")
        # Every event names this run, so a client can ignore a stale run's late event.
        self.assertTrue(all(e["run_id"] == run.id for e in events))

        middle = [(e["type"], e["node_type"], e.get("status")) for e in events[1:-1]]
        self.assertEqual(
            middle,
            [
                ("node_started", "prompt", None),
                ("node_finished", "prompt", "completed"),
                ("node_started", "custom_input", None),
                ("node_finished", "custom_input", "completed"),
            ],
        )

    async def test_a_failing_run_emits_run_failed(self):
        # An if_condition whose child never produced a response_value fails
        # the run loudly (IfConditionNotEvaluable) — the realtime layer must
        # surface run_failed, not just go silent.
        check = await sync_to_async(WorkflowNode.objects.create)(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.IF_CONDITION, label="Check",
            config={"success_condition": {"operator": "equals", "value": "x"}},
        )
        await sync_to_async(WorkflowEdge.objects.create)(
            workflow=self.workflow, source_node=self.prompt, target_node=check, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        # child get_answer with no prompt -> empty answer -> no response_value
        child = await sync_to_async(WorkflowNode.objects.create)(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="ChildAns",
            parent_node=check, config={"prompt_builder": {"steps": []}, "response_value": {"key": "missing"}},
        )
        target = await sync_to_async(WorkflowNode.objects.create)(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="OnTrue"
        )
        await sync_to_async(WorkflowEdge.objects.create)(
            workflow=self.workflow, source_node=check, target_node=target, edge_type=WorkflowEdge.EdgeType.CONDITION_TRUE
        )
        # remove the passing Var edge so the failing branch is what runs
        await sync_to_async(WorkflowEdge.objects.filter(workflow=self.workflow, target_node=self.var).delete)()

        communicator = await self._connected_member()
        with self.assertRaises(Exception):
            await sync_to_async(run_workflow)(self.workflow, self.session, self.message.id)

        # Drain until a terminal event (run_failed is emitted right before the
        # raise, so it's already queued) — never wait on a timeout, which
        # would leave a cancelled receive future and break teardown.
        received = []
        while True:
            event = await communicator.receive_json_from(timeout=3)
            received.append(event)
            if event["type"] in ("run_failed", "run_completed"):
                break
        await communicator.disconnect()
        self.assertEqual(received[-1]["type"], "run_failed", received)
        self.assertFalse(any(e["type"] == "run_completed" for e in received), received)
