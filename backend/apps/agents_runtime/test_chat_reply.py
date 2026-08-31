from unittest.mock import patch

from django.test import TransactionTestCase

from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project

from .chat_reply import run_workflow_for_message
from .models import WorkflowRun


# TransactionTestCase, not TestCase — same reasoning as test_compiler.py's own
# RunWorkflowTests: the checkpointer uses its own real psycopg connection.
class RunWorkflowForMessageTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("chatreply")
        self.workflow = make_agent_workflow(self.project, name="Chat reply test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_final_reply_filled_from_this_engines_own_cached_answer(self, mock_generate):
        mock_generate.return_value = {"summary": "The real answer."}
        final_node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Final Answer",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Summarize."}]},
                "response_value": {"key": "summary"},
            },
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=final_node, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        assistant_message = AgentChatMessage.objects.create(
            session=self.session, role="assistant", content="", status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
        )

        run, final_state = run_workflow_for_message(self.session, message, assistant_message)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        assistant_message.refresh_from_db()
        self.assertEqual(assistant_message.content, "The real answer.")
        self.assertEqual(assistant_message.status, AgentChatMessage.Status.FINAL)
        self.assertEqual(assistant_message.current_step, "Preparing the final answer…")

    def test_no_final_node_still_finalizes_status_leaving_content_untouched(self):
        # Two top-level Get Answer nodes with no outgoing edges — an
        # ambiguous shape find_final_get_answer_node deliberately doesn't
        # guess at.
        a = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="A",
            config={"prompt_builder": {"steps": []}},
        )
        b = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="B",
            config={"prompt_builder": {"steps": []}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=a, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=b, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        assistant_message = AgentChatMessage.objects.create(
            session=self.session, role="assistant", content="placeholder", status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
        )

        run_workflow_for_message(self.session, message, assistant_message)

        assistant_message.refresh_from_db()
        self.assertEqual(assistant_message.content, "placeholder")
        self.assertEqual(assistant_message.status, AgentChatMessage.Status.FINAL)

    def test_no_assistant_message_is_a_safe_no_op(self):
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        run, final_state = run_workflow_for_message(self.session, message)  # must not raise
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)


class PauseResumeFinalizationTests(TransactionTestCase):
    """The full chat loop across a human interruption: a
    project_intervention leaves the reply pending, and resume_workflow_for_message
    completes it once the reviewer answers."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("pauseresume")
        self.workflow = make_agent_workflow(self.project, name="Pause/resume test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_reply_stays_pending_while_paused_then_finalizes_on_resume(self, mock_generate):
        from .chat_reply import resume_workflow_for_message

        mock_generate.return_value = {"answer": "The reviewed answer."}
        review = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.PROJECT_INTERVENTION, label="Review",
            config={"intervention_mode": "approve_reject"},
        )
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Answer."}]}, "response_value": {"key": "answer"}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=review, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=review, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        assistant = AgentChatMessage.objects.create(
            session=self.session, role="assistant", content="", status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
        )

        # First pass: pauses at the intervention. A paused run
        # surfaces on the reply as PENDING_USER_INPUT with the interrupt
        # payload (so the chat can render an answer control), not a silent
        # PENDING_WORKFLOW_RESULT.
        run, _ = run_workflow_for_message(self.session, message, assistant_message=assistant)
        run.refresh_from_db()
        assistant.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertEqual(assistant.status, AgentChatMessage.Status.PENDING_USER_INPUT)
        self.assertEqual(assistant.pending_interrupt["node_label"], "Review")
        self.assertEqual(assistant.content, "")
        self.assertEqual(run.message_id, message.id)  # run remembers its trigger

        # Resume: completes, reply finalized from the final Get Answer.
        run, _ = resume_workflow_for_message(run, {"decision": "approve"})
        run.refresh_from_db()
        assistant.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(assistant.status, AgentChatMessage.Status.FINAL)
        self.assertEqual(assistant.content, "The reviewed answer.")


class AskUserChatSurfacingTests(TransactionTestCase):
    """A paused ask_user surfaces its question on the
    assistant reply (PENDING_USER_INPUT + pending_interrupt) so the chat can
    render an answer control over the existing polling; answering resumes it."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("asksurface")
        self.workflow = make_agent_workflow(self.project, name="Ask surface test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_paused_ask_user_puts_the_question_on_the_reply_then_answering_resumes(self, mock_generate):
        from .chat_reply import resume_workflow_for_message

        mock_generate.return_value = {"answer": "picked"}
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Pick",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Which table?"}]},
                "answer_mode": "single_choice", "choices_source": "static", "choices": ["a", "b"],
            },
        )
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Answer."}]}, "response_value": {"key": "answer"}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=ask, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        assistant = AgentChatMessage.objects.create(
            session=self.session, role="assistant", content="", status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
        )
        run, _ = run_workflow_for_message(self.session, message, assistant_message=assistant)

        assistant.refresh_from_db()
        self.assertEqual(assistant.status, AgentChatMessage.Status.PENDING_USER_INPUT)
        self.assertEqual(assistant.pending_interrupt["question"], "Which table?")
        self.assertEqual(assistant.pending_interrupt["choices"], ["a", "b"])
        self.assertEqual(assistant.pending_interrupt["answer_mode"], "single_choice")
        self.assertEqual(assistant.pending_interrupt["run_id"], run.id)

        run, _ = resume_workflow_for_message(run, {"answer": "a"})
        assistant.refresh_from_db()
        self.assertEqual(assistant.status, AgentChatMessage.Status.FINAL)
        self.assertIsNone(assistant.pending_interrupt)
        self.assertEqual(assistant.content, "picked")


class StreamingFinalReplyTests(TransactionTestCase):
    """The workflow's final Get Answer node, flagged config.stream,
    streams its reply token by token: `token` events on the realtime channel,
    and the assembled plain text written straight onto the assistant reply
    (never the structured JSON path). A non-flagged final node is unchanged."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("stream")
        self.workflow = make_agent_workflow(self.project, name="Stream test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _make_final(self, stream=True):
        config = {"prompt_builder": {"steps": [{"type": "manual", "text": "Summarize."}]}}
        if stream:
            config["stream"] = True
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final Answer", config=config
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=final,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        return final

    def _run(self):
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        assistant = AgentChatMessage.objects.create(
            session=self.session, role="assistant", content="", status=AgentChatMessage.Status.PENDING_WORKFLOW_RESULT
        )
        run, _ = run_workflow_for_message(self.session, message, assistant_message=assistant)
        assistant.refresh_from_db()
        return run, assistant

    @patch("apps.agents_realtime.events.publish_run_event")
    @patch("apps.agents_runtime.actions.generate_text_stream")
    def test_flagged_final_node_streams_tokens_and_writes_the_reply(self, mock_stream, mock_publish):
        mock_stream.side_effect = lambda **kw: iter(["Rev", "enue ", "grew 12%."])
        self._make_final(stream=True)

        run, assistant = self._run()

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        # The reply is the assembled streamed text, not JSON.
        self.assertEqual(assistant.content, "Revenue grew 12%.")
        self.assertEqual(assistant.status, AgentChatMessage.Status.FINAL)
        # One token event per delta, carrying the deltas in order.
        token_texts = [
            event["text"]
            for (_session_id, event), _kw in mock_publish.call_args_list
            if event.get("type") == "token"
        ]
        self.assertEqual(token_texts, ["Rev", "enue ", "grew 12%."])

    @patch("apps.agents_runtime.actions.generate_structured")
    @patch("apps.agents_runtime.actions.generate_text_stream")
    def test_unflagged_final_node_uses_the_structured_path_not_streaming(self, mock_stream, mock_structured):
        mock_structured.return_value = {"summary": "structured answer"}
        final = self._make_final(stream=False)
        final.config = {**final.config, "response_value": {"key": "summary"}}
        final.save(update_fields=["config"])

        _run, assistant = self._run()

        mock_stream.assert_not_called()
        self.assertEqual(assistant.content, "structured answer")
        self.assertEqual(assistant.status, AgentChatMessage.Status.FINAL)

    @patch("apps.agents_realtime.events.publish_run_event")
    @patch("apps.agents_runtime.actions.generate_text_stream")
    def test_streaming_llm_error_finalizes_the_reply_gracefully(self, mock_stream, _mock_publish):
        from apps.llm.client import LLMError

        def boom(**kw):
            raise LLMError("provider down")
            yield  # pragma: no cover — makes this a generator

        mock_stream.side_effect = boom
        self._make_final(stream=True)

        run, assistant = self._run()

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(assistant.status, AgentChatMessage.Status.FINAL)
        self.assertIn("couldn't produce an answer", assistant.content)
        self.assertIn("provider down", assistant.content)
