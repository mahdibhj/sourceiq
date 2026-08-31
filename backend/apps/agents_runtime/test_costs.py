"""Tests for run/agent spend aggregation (Ops console — per-run cost)."""

from unittest.mock import patch

from django.test import TestCase

from apps.agents_studio.models import WorkflowDefinition, WorkflowNode
from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
from apps.agents_workspace.tests import make_datasource, make_project
from apps.llm.models import LLMCallLog, LLMProviderConfig

from .costs import run_spend, run_spend_map


class RunSpendTests(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("runspend")
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="RS", created_by=self.user)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )

    def _run(self):
        from apps.agents_runtime.models import WorkflowRun

        return WorkflowRun.objects.create(workflow=self.workflow, session=self.session)

    def _log(self, run_id, prompt_tokens, completion_tokens):
        LLMCallLog.objects.create(
            project=self.project, task_name="agents_workspace_get_answer",
            provider=LLMProviderConfig.Provider.CLAUDE, scope_type=LLMCallLog.ScopeType.GET_ANSWER,
            scope_id=self.workflow.id, workflow_run_id=run_id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        )

    def test_run_spend_aggregates_only_that_runs_calls(self):
        run_a = self._run()
        run_b = self._run()
        self._log(run_a.id, 1000, 500)
        self._log(run_a.id, 2000, 0)
        self._log(run_b.id, 100, 100)

        spend_a = run_spend(run_a)
        self.assertEqual(spend_a["llm_calls"], 2)
        self.assertEqual(spend_a["total_tokens"], 3500)
        spend_b = run_spend(run_b)
        self.assertEqual(spend_b["total_tokens"], 200)

    def test_run_spend_map_is_one_pass_over_all_runs(self):
        run_a = self._run()
        run_b = self._run()
        self._log(run_a.id, 1000, 0)
        result = run_spend_map([run_a.id, run_b.id])
        self.assertEqual(result[run_a.id]["total_tokens"], 1000)
        self.assertEqual(result[run_b.id]["total_tokens"], 0)  # no calls -> zeros, not missing


class RunIdStampingTests(TestCase):
    """The run_id threaded into the state is stamped onto the Get Answer LLM
    call log — proving per-run cost is actually attributable end to end."""

    def setUp(self):
        _, self.user, self.project = make_project("stamp")
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="S", created_by=self.user)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        self.node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="A",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Answer"}]}},
        )

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_get_answer_stamps_the_run_id_on_its_llm_log(self, mock_generate):
        from .actions import get_answer_node

        mock_generate.return_value = {"ok": True}
        state = {
            "node_outputs": {},
            "trigger": {"session_id": self.session.id, "message_id": self.message.id},
            "loop_stack": [],
            "run_id": 4242,
        }
        get_answer_node(state, self.node)
        self.assertEqual(mock_generate.call_args.kwargs["workflow_run_id"], 4242)
