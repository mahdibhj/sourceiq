"""Tests for the autonomous reasoning loop (AUTONOMOUS_AGENT.md, autonomy level N2)."""

from unittest.mock import patch

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.agents_studio.models import AgentCharter, AgentCharterVersion
from apps.agents_workspace.tests import make_datasource, make_project
from apps.llm.models import LLMCallLog, LLMProviderConfig

from .models import WorkflowNodeRun, WorkflowRun
from .reasoning import run_autonomous


class ReasoningLoopTests(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("reasoning")

    def _charter(self, granted_tools, data_scope=None):
        charter = AgentCharter.objects.create(
            project=self.project, name="C", objective="Find revenue", success_definition="A number is produced",
            granted_tools=granted_tools, data_scope=data_scope or {}, created_by=self.user, max_iterations=5,
        )
        AgentCharterVersion.objects.create(charter=charter, version_number=1, snapshot=charter.snapshot())
        return charter

    @patch("apps.agents_runtime.tool_runtime.generate_structured")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_run_executes_a_granted_tool_then_finishes(self, mock_decide, mock_tool):
        charter = self._charter(["get_answer"])
        mock_decide.side_effect = [
            {"finish": False, "action": {"tool": "get_answer", "args": {"prompt": "What is revenue?"}, "intent": "reason"}},
            {"finish": True, "answer": "Revenue is 1000", "coverage": "all covered"},
            {"verdict": "PASS", "gaps": [], "evidence": "checks out"},  # the critic
        ]
        mock_tool.return_value = {"total": 1000}

        run = run_autonomous(charter, triggered_by=self.user)

        run.refresh_from_db()
        self.assertEqual(run.kind, WorkflowRun.Kind.AUTONOMOUS)
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(run.charter_version.version_number, 1)
        self.assertIsNone(run.workflow_id)
        self.assertIsNone(run.session_id)
        self.assertEqual(run.result["answer"], "Revenue is 1000")
        # One action recorded, with its output.
        node_runs = list(run.node_runs.all())
        self.assertEqual(len(node_runs), 1)
        self.assertEqual(node_runs[0].node_type, "get_answer")
        self.assertEqual(node_runs[0].status, WorkflowNodeRun.Status.COMPLETED)
        self.assertEqual(node_runs[0].output["answer"], {"total": 1000})

    @patch("apps.agents_runtime.tool_runtime.run_read_only_query")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_execute_query_runs_against_the_charter_datasource(self, mock_decide, mock_query):
        ds = make_datasource(self.project, self.user)
        charter = self._charter(["execute_query"], data_scope={"datasource_ids": [ds.id]})
        mock_decide.side_effect = [
            {"finish": False, "action": {"tool": "execute_query", "args": {"sql": "SELECT 1"}, "intent": "count"}},
            {"finish": True, "answer": "done", "coverage": "counted the rows"},
            {"verdict": "PASS", "gaps": [], "evidence": "1 row"},  # the critic
        ]
        mock_query.return_value = {"columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False}

        run = run_autonomous(charter, triggered_by=self.user)

        mock_query.assert_called_once_with(ds, "SELECT 1")
        node_run = run.node_runs.get(node_type="execute_query")
        self.assertEqual(node_run.status, WorkflowNodeRun.Status.COMPLETED)
        self.assertEqual(node_run.output["result"]["row_count"], 1)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_an_ungranted_tool_is_refused_and_never_executed(self, mock_decide):
        # execute_query is NOT granted — a decision naming it is refused, deny by default.
        charter = self._charter(["get_answer"])
        mock_decide.return_value = {
            "finish": False, "action": {"tool": "execute_query", "args": {"sql": "SELECT 1"}, "intent": "sneak"}
        }
        with patch("apps.agents_runtime.tool_runtime.run_read_only_query") as mock_query:
            run = run_autonomous(charter, triggered_by=self.user)
            mock_query.assert_not_called()
        node_run = run.node_runs.first()
        self.assertEqual(node_run.status, WorkflowNodeRun.Status.FAILED)
        self.assertIn("not granted", node_run.error_message)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_granted_but_non_executable_tool_is_refused(self, mock_decide):
        # catalog_data is a real tool but has no autonomous executor in v1 — even
        # if granted, it isn't in the executable menu, so it's refused.
        charter = self._charter(["catalog_data"])
        mock_decide.return_value = {
            "finish": False, "action": {"tool": "catalog_data", "args": {}, "intent": "load"}
        }
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.node_runs.first().status, WorkflowNodeRun.Status.FAILED)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_finishing_immediately_produces_no_actions(self, mock_decide):
        charter = self._charter(["get_answer"])
        mock_decide.side_effect = [
            {"finish": True, "answer": "nothing to do", "coverage": "nothing was needed"},
            {"verdict": "PASS", "gaps": [], "evidence": "ok"},
        ]
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(run.node_runs.count(), 0)
        self.assertEqual(run.result["answer"], "nothing to do")
        self.assertEqual(run.result["critic_verdict"], "PASS")

    @patch("apps.agents_runtime.tool_runtime.generate_structured")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_the_iteration_cap_bounds_a_never_finishing_agent(self, mock_decide, mock_tool):
        charter = self._charter(["get_answer"])
        charter.max_iterations = 3
        charter.on_budget_exhausted = AgentCharter.OnBudgetExhausted.HALT
        charter.save(update_fields=["max_iterations", "on_budget_exhausted"])
        # Always asks for another action (varied args, so it's the iteration cap
        # that stops it, not the oscillation guard), never finishes.
        mock_decide.side_effect = [
            {"finish": False, "action": {"tool": "get_answer", "args": {"prompt": f"q{i}"}, "intent": "loop"}}
            for i in range(10)
        ]
        mock_tool.return_value = {"x": 1}
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)  # HALT disposition
        self.assertEqual(run.node_runs.count(), 3)  # capped at max_iterations
        self.assertIn("iterations", run.result["coverage"])


class BudgetEnforcementTests(TestCase):
    """Hard budgets enforced by the runtime, plus non-progression
    and oscillation guards."""

    def setUp(self):
        _, self.user, self.project = make_project("budget")

    def _charter(self, **overrides):
        defaults = dict(
            project=self.project, name="B", objective="do", granted_tools=["get_answer"],
            created_by=self.user, on_budget_exhausted=AgentCharter.OnBudgetExhausted.HALT,
        )
        defaults.update(overrides)
        charter = AgentCharter.objects.create(**defaults)
        AgentCharterVersion.objects.create(charter=charter, version_number=1, snapshot=charter.snapshot())
        return charter

    def _run(self, charter):
        return WorkflowRun.objects.create(kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=charter.versions.first())

    def test_run_budget_exceeded_flags_each_ceiling(self):
        from .reasoning import _run_budget_exceeded

        charter = self._charter(max_iterations=2, max_tool_calls=2, max_tokens=100, max_cost_usd=1.0, max_wall_clock_s=600)
        run = self._run(charter)
        started = run.started_at
        self.assertIsNone(_run_budget_exceeded(run, charter, 0, 0, started))
        self.assertEqual(_run_budget_exceeded(run, charter, 2, 0, started), "iterations")
        self.assertEqual(_run_budget_exceeded(run, charter, 0, 2, started), "tool calls")

    def test_token_ceiling_is_read_from_the_run_llm_logs(self):
        from .reasoning import _run_budget_exceeded

        charter = self._charter(max_tokens=1000)
        run = self._run(charter)
        LLMCallLog.objects.create(
            project=self.project, task_name="x", provider=LLMProviderConfig.Provider.CLAUDE,
            scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS, workflow_run_id=run.id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=800, completion_tokens=300,
        )
        self.assertEqual(_run_budget_exceeded(run, charter, 0, 0, run.started_at), "tokens")

    def test_wall_clock_zero_halts_immediately_via_the_loop(self):
        charter = self._charter(max_wall_clock_s=0)
        with patch("apps.agents_runtime.reasoning.generate_structured") as mock_decide:
            run = run_autonomous(charter, triggered_by=self.user)
            mock_decide.assert_not_called()  # budget checked before the first turn
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)  # HALT disposition
        self.assertIn("Halted", run.result["coverage"])

    def test_escalate_disposition_pauses_the_run(self):
        charter = self._charter(max_iterations=0, on_budget_exhausted=AgentCharter.OnBudgetExhausted.ESCALATE)
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertIn("Escalated", run.result["coverage"])

    @patch("apps.agents_runtime.tool_runtime.generate_structured")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_oscillation_is_detected(self, mock_decide, mock_tool):
        charter = self._charter(max_iterations=20)
        mock_decide.return_value = {"finish": False, "action": {"tool": "get_answer", "args": {"prompt": "same"}, "intent": "x"}}
        mock_tool.return_value = {"a": 1}
        run = run_autonomous(charter, triggered_by=self.user)
        # Oscillation escalates (§7.5) — a resumable pause, not a hard failure.
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertIn("oscillation", run.pending_interrupt["reason"])

    @patch("apps.agents_runtime.tool_runtime.generate_structured")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_non_progression_is_detected(self, mock_decide, mock_tool):
        charter = self._charter(max_iterations=20)
        # Vary args so it's not oscillation, but every call fails -> no progress.
        mock_decide.side_effect = [
            {"finish": False, "action": {"tool": "get_answer", "args": {"prompt": f"q{i}"}, "intent": "x"}}
            for i in range(10)
        ]
        mock_tool.side_effect = __import__("apps.llm.client", fromlist=["LLMError"]).LLMError("boom")
        run = run_autonomous(charter, triggered_by=self.user)
        # Non-progression escalates (§7.1) — a resumable pause, not a hard failure.
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertIn("no progress", run.pending_interrupt["reason"])


class CharterPeriodSpendTests(APITestCase):
    """The per-charter/period budget is admission control: a new run
    is refused when the window's spend ceiling is reached."""

    def setUp(self):
        self.org, self.user, self.project = make_project("period")
        self.client.force_authenticate(self.user)
        self.charter = AgentCharter.objects.create(
            project=self.project, name="P", objective="do", granted_tools=["get_answer"],
            period_max_cost_usd=0.01, created_by=self.user,
        )
        AgentCharterVersion.objects.create(charter=self.charter, version_number=1, snapshot=self.charter.snapshot())
        self.url = f"/api/v1/projects/{self.project.id}/agent-charters/{self.charter.id}/run/"

    @patch("apps.agents_runtime.tasks.drive_autonomous_run_task.delay")
    def test_run_is_refused_when_the_period_budget_is_exhausted(self, mock_delay):
        prior = WorkflowRun.objects.create(kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first())
        LLMCallLog.objects.create(
            project=self.project, task_name="x", provider=LLMProviderConfig.Provider.CLAUDE,
            scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS, workflow_run_id=prior.id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=100000, completion_tokens=100000,
        )
        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data["code"], "period_budget_exhausted")
        mock_delay.assert_not_called()


class CriticTests(TestCase):
    """The adversarial critic gates the finish; a coverage-less
    finish is rejected; PASS/RETRY/ABORT/ESCALATE route the run."""

    def setUp(self):
        _, self.user, self.project = make_project("critic")

    def _charter(self, **overrides):
        defaults = dict(
            project=self.project, name="Cr", objective="do", success_definition="a real number",
            granted_tools=["get_answer"], created_by=self.user, max_iterations=6,
        )
        defaults.update(overrides)
        charter = AgentCharter.objects.create(**defaults)
        AgentCharterVersion.objects.create(charter=charter, version_number=1, snapshot=charter.snapshot())
        return charter

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_coverage_less_finish_is_rejected(self, mock_decide):
        charter = self._charter(max_iterations=2, on_budget_exhausted=AgentCharter.OnBudgetExhausted.HALT)
        # Always finishes with NO coverage -> rejected every time -> hits the cap.
        mock_decide.return_value = {"finish": True, "answer": "42", "coverage": ""}
        run = run_autonomous(charter, triggered_by=self.user)
        # Never accepted -> no critic PASS, terminated by the iteration budget.
        self.assertNotEqual(run.result.get("critic_verdict"), "PASS")
        self.assertIn("iterations", run.result["coverage"])

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_critic_abort_fails_the_run(self, mock_decide):
        charter = self._charter()
        mock_decide.side_effect = [
            {"finish": True, "answer": "guess", "coverage": "maybe"},
            {"verdict": "ABORT", "gaps": ["not derivable"], "evidence": "no data"},
        ]
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.FAILED)
        self.assertEqual(run.result["critic_verdict"], "ABORT")

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_critic_escalate_pauses_the_run(self, mock_decide):
        charter = self._charter()
        mock_decide.side_effect = [
            {"finish": True, "answer": "unsure", "coverage": "partial"},
            {"verdict": "ESCALATE", "gaps": ["needs a human"], "evidence": ""},
        ]
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertEqual(run.pending_interrupt["reason"], "critic requested escalation")

    @patch("apps.agents_runtime.tool_runtime.generate_structured")
    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_critic_retry_makes_the_agent_keep_working_then_pass(self, mock_decide, mock_tool):
        charter = self._charter()
        mock_decide.side_effect = [
            {"finish": True, "answer": "first try", "coverage": "c1"},           # finish attempt 1
            {"verdict": "RETRY", "gaps": ["dig deeper"], "evidence": ""},        # critic rejects
            {"finish": False, "action": {"tool": "get_answer", "args": {"prompt": "dig"}, "intent": "dig"}},  # keeps working
            {"finish": True, "answer": "better", "coverage": "c2"},              # finish attempt 2
            {"verdict": "PASS", "gaps": [], "evidence": "ok"},                   # critic accepts
        ]
        mock_tool.return_value = {"v": 1}
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(run.result["answer"], "better")
        self.assertEqual(run.result["critic_verdict"], "PASS")
        self.assertEqual(run.node_runs.count(), 1)  # the one dig action


class EscalationAndCancelTests(TestCase):
    """Resumable escalation (checkpoint + resume) and cooperative
    cancel of a RUNNING autonomous run."""

    def setUp(self):
        _, self.user, self.project = make_project("escalate")

    def _charter(self, **overrides):
        defaults = dict(
            project=self.project, name="E", objective="do", success_definition="a real number",
            granted_tools=["get_answer"], created_by=self.user, max_iterations=8,
        )
        defaults.update(overrides)
        charter = AgentCharter.objects.create(**defaults)
        AgentCharterVersion.objects.create(charter=charter, version_number=1, snapshot=charter.snapshot())
        return charter

    def _run(self, charter):
        return WorkflowRun.objects.create(kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=charter.versions.first())

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_critic_escalate_pauses_with_a_resumable_checkpoint(self, mock_decide):
        charter = self._charter()
        mock_decide.side_effect = [
            {"finish": True, "answer": "unsure", "coverage": "partial"},
            {"verdict": "ESCALATE", "gaps": ["needs a human"], "evidence": ""},
        ]
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertIsNotNone(run.pause_state)  # checkpointed
        self.assertEqual(run.pending_interrupt["reason"], "critic requested escalation")
        self.assertEqual(run.pending_interrupt["gaps"], ["needs a human"])

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_resume_continues_the_loop_to_completion(self, mock_decide):
        from .reasoning import drive_autonomous_run, resume_autonomous_run

        charter = self._charter()
        # First drive: escalate.
        mock_decide.side_effect = [
            {"finish": True, "answer": "unsure", "coverage": "partial"},
            {"verdict": "ESCALATE", "gaps": ["clarify"], "evidence": ""},
        ]
        run = run_autonomous(charter, triggered_by=self.user)
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)

        # Human resumes with guidance; the loop continues and this time passes.
        mock_decide.side_effect = [
            {"finish": True, "answer": "1000", "coverage": "computed with the hint"},
            {"verdict": "PASS", "gaps": [], "evidence": "ok"},
        ]
        resume_autonomous_run(run, human_answer="the number is 1000")
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)
        drive_autonomous_run(run, triggered_by=self.user)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(run.result["answer"], "1000")
        # The human's guidance was carried into the resumed history.
        self.assertIsNone(run.pause_state)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_cancelled_run_stops_at_the_next_turn(self, mock_decide):
        from .reasoning import drive_autonomous_run

        charter = self._charter()
        run = self._run(charter)
        run.status = WorkflowRun.Status.CANCELLED  # cancelled before driving
        run.save(update_fields=["status"])
        drive_autonomous_run(run, triggered_by=self.user)
        mock_decide.assert_not_called()  # the cancel check precedes the first decision
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.CANCELLED)


class EscalationApiTests(APITestCase):
    """The Ops inbox + cancel/resume endpoints."""

    def setUp(self):
        self.org, self.user, self.project = make_project("escapi")
        self.client.force_authenticate(self.user)
        self.charter = AgentCharter.objects.create(
            project=self.project, name="A", objective="do", granted_tools=["get_answer"], created_by=self.user
        )
        AgentCharterVersion.objects.create(charter=self.charter, version_number=1, snapshot=self.charter.snapshot())

    def _paused_run(self):
        return WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first(),
            status=WorkflowRun.Status.PAUSED, pending_interrupt={"reason": "critic requested escalation", "gaps": ["x"]},
            pause_state={"history": []},
        )

    def test_inbox_lists_paused_runs_with_context(self):
        self._paused_run()
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-escalations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["pending_interrupt"]["reason"], "critic requested escalation")
        self.assertEqual(response.data[0]["charter_name"], "A")

    def test_cancel_a_paused_autonomous_run(self):
        run = self._paused_run()
        response = self.client.post(f"/api/v1/projects/{self.project.id}/agent-runs/{run.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.CANCELLED)

    def test_cancel_a_running_autonomous_run_flags_it(self):
        run = WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first(),
            status=WorkflowRun.Status.RUNNING,
        )
        response = self.client.post(f"/api/v1/projects/{self.project.id}/agent-runs/{run.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.CANCELLED)

    @patch("apps.agents_runtime.tasks.drive_autonomous_run_task.delay")
    def test_resume_a_paused_run_dispatches_the_drive_task(self, mock_delay):
        run = self._paused_run()
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/agent-runs/{run.id}/resume/", {"answer": "go"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)
        mock_delay.assert_called_once_with(run.id, self.user.id)

    def test_cannot_resume_a_non_paused_run(self):
        run = WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first(),
            status=WorkflowRun.Status.COMPLETED,
        )
        response = self.client.post(f"/api/v1/projects/{self.project.id}/agent-runs/{run.id}/resume/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)


class AutonomousRunTraceApiTests(APITestCase):
    """The live trace of an autonomous run: its reasoning steps +
    status + spend."""

    def setUp(self):
        self.org, self.user, self.project = make_project("trace")
        self.client.force_authenticate(self.user)
        self.charter = AgentCharter.objects.create(
            project=self.project, name="T", objective="do", granted_tools=["get_answer"], created_by=self.user
        )
        AgentCharterVersion.objects.create(charter=self.charter, version_number=1, snapshot=self.charter.snapshot())
        self.run = WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first(),
            status=WorkflowRun.Status.COMPLETED, result={"answer": "42", "coverage": "done", "critic_verdict": "PASS"},
        )
        WorkflowNodeRun.objects.create(
            run=self.run, node_label="reason", node_type="get_answer",
            status=WorkflowNodeRun.Status.COMPLETED, output={"kind": "get_answer", "answer": {"n": 42}},
        )

    def test_trace_returns_the_steps_status_and_spend(self):
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-runs/{self.run.id}/trace/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "completed")
        self.assertEqual(response.data["result"]["critic_verdict"], "PASS")
        self.assertEqual(len(response.data["steps"]), 1)
        self.assertEqual(response.data["steps"][0]["node_type"], "get_answer")
        self.assertIn("spend", response.data)

    def test_trace_is_scoped_to_the_project(self):
        _, other_user, other_project = make_project("othertrace")
        self.client.force_authenticate(other_user)
        response = self.client.get(f"/api/v1/projects/{other_project.id}/agent-runs/{self.run.id}/trace/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
