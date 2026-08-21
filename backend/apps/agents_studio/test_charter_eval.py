"""Tests for the per-charter evaluation harness (AUTONOMOUS_AGENT.md phase 4,
N2 Phase G) — a case = an objective + an assertion on the run's final answer,
replayed through the real reasoning loop under the charter's own contract."""

from unittest.mock import patch

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.agents_runtime.models import WorkflowRun
from apps.agents_workspace.tests import make_project
from apps.llm.models import LLMCallLog, LLMProviderConfig

from .models import AgentCharter, AgentCharterEvalCase, AgentCharterVersion
from .tasks import run_charter_eval_case_task


def _charter(project, user, **overrides):
    defaults = dict(
        project=project, name="Revenue", objective="Find revenue", success_definition="A number is produced",
        granted_tools=["get_answer"], created_by=user, max_iterations=5,
    )
    defaults.update(overrides)
    charter = AgentCharter.objects.create(**defaults)
    AgentCharterVersion.objects.create(charter=charter, version_number=1, snapshot=charter.snapshot())
    return charter


class CharterEvalRunnerTests(TestCase):
    """The runner itself: it drives the real loop, then asserts on the answer."""

    def setUp(self):
        _, self.user, self.project = make_project("evalrun")
        self.charter = _charter(self.project, self.user)

    def _case(self, **overrides):
        defaults = dict(charter=self.charter, name="c", objective="", assert_operator="contains", assert_value="1000")
        defaults.update(overrides)
        return AgentCharterEvalCase.objects.create(**defaults)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_met_assertion_passes_and_records_the_run(self, mock_decide):
        case = self._case()
        mock_decide.side_effect = [
            {"finish": True, "answer": "Revenue is 1000", "coverage": "all of it"},
            {"verdict": "PASS", "gaps": [], "evidence": "checks out"},
        ]

        run_charter_eval_case_task(case.id, self.user.id)

        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.PASSED)
        self.assertEqual(case.last_actual, "Revenue is 1000")
        self.assertEqual(case.last_critic_verdict, "PASS")
        self.assertIsNotNone(case.last_run_at)
        # The verdict is traceable back to a real, inspectable autonomous run.
        run = WorkflowRun.objects.get(pk=case.last_run_id)
        self.assertEqual(run.kind, WorkflowRun.Kind.AUTONOMOUS)
        self.assertEqual(run.eval_case_id, case.id)
        self.assertEqual(run.charter_version, self.charter.versions.first())
        self.assertIsNotNone(case.last_cost_usd)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_an_unmet_assertion_fails_without_erroring(self, mock_decide):
        case = self._case(assert_value="9999")
        mock_decide.side_effect = [
            {"finish": True, "answer": "Revenue is 1000", "coverage": "all of it"},
            {"verdict": "PASS", "gaps": [], "evidence": "checks out"},
        ]

        run_charter_eval_case_task(case.id, self.user.id)

        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.FAILED)
        self.assertEqual(case.last_actual, "Revenue is 1000")

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_case_objective_overrides_the_charters_own(self, mock_decide):
        case = self._case(objective="Find margins instead", assert_value="margins")
        mock_decide.side_effect = [
            {"finish": True, "answer": "margins are 12%", "coverage": "all of it"},
            {"verdict": "PASS", "gaps": [], "evidence": "ok"},
        ]

        run_charter_eval_case_task(case.id, self.user.id)

        # The overridden objective is what the loop actually pursued...
        prompt = mock_decide.call_args_list[0].kwargs["prompt"]
        self.assertIn("Find margins instead", prompt)
        self.assertNotIn("Find revenue", prompt)
        # ...and the run records it, so it is never audited against the charter
        # version's objective, which it did not run.
        case.refresh_from_db()
        run = WorkflowRun.objects.get(pk=case.last_run_id)
        self.assertEqual(run.objective_override, "Find margins instead")

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_blank_case_objective_runs_the_charters_own(self, mock_decide):
        case = self._case()
        mock_decide.side_effect = [
            {"finish": True, "answer": "1000", "coverage": "c"},
            {"verdict": "PASS", "gaps": [], "evidence": "ok"},
        ]

        run_charter_eval_case_task(case.id, self.user.id)

        self.assertIn("Find revenue", mock_decide.call_args_list[0].kwargs["prompt"])

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_run_that_never_answers_is_an_error_not_a_failed_assertion(self, mock_decide):
        """An escalated/aborted run didn't fail its assertion — it never produced
        one. Conflating the two would make a suite's pass rate unreadable."""
        case = self._case()
        mock_decide.side_effect = [
            {"finish": True, "answer": "unsure", "coverage": "partial"},
            {"verdict": "ESCALATE", "gaps": ["needs a human"], "evidence": ""},
        ]

        run_charter_eval_case_task(case.id, self.user.id)

        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.ERROR)
        self.assertIn("paused", case.last_actual)
        self.assertEqual(WorkflowRun.objects.get(pk=case.last_run_id).status, WorkflowRun.Status.PAUSED)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_an_eval_run_is_bounded_by_the_charters_own_budgets(self, mock_decide):
        """An evaluation that could outspend a production run would measure the
        wrong system — the case inherits the contract, it doesn't relax it."""
        charter = _charter(
            self.project, self.user, name="Tight", max_iterations=2,
            on_budget_exhausted=AgentCharter.OnBudgetExhausted.HALT,
        )
        case = AgentCharterEvalCase.objects.create(charter=charter, assert_value="never")
        mock_decide.return_value = {
            "finish": False, "action": {"tool": "get_answer", "args": {"prompt": "again"}, "intent": "loop"}
        }

        with patch("apps.agents_runtime.tool_runtime.generate_structured") as mock_tool:
            mock_tool.return_value = {"v": 1}
            run_charter_eval_case_task(case.id, self.user.id)

        case.refresh_from_db()
        run = WorkflowRun.objects.get(pk=case.last_run_id)
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIn("iterations", run.result["coverage"])

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_a_case_is_not_run_at_all_once_the_period_budget_is_exhausted(self, mock_decide):
        """`run-all` admits a whole suite in one request and the cases then run
        concurrently — so the ceiling is re-checked per case, not only at the
        endpoint, or a large suite would outspend it."""
        case = self._case()
        self.charter.period_max_cost_usd = 0.01
        self.charter.save(update_fields=["period_max_cost_usd"])
        prior = WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first()
        )
        LLMCallLog.objects.create(
            project=self.project, task_name="x", provider=LLMProviderConfig.Provider.CLAUDE,
            scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS, workflow_run_id=prior.id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=100000, completion_tokens=100000,
        )

        run_charter_eval_case_task(case.id, self.user.id)

        mock_decide.assert_not_called()
        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.ERROR)
        self.assertIn("budget", case.last_actual)
        self.assertIsNone(case.last_run_id)

    @patch("apps.agents_runtime.reasoning.generate_structured")
    def test_an_unexpected_failure_is_captured_as_an_error(self, mock_decide):
        case = self._case()
        mock_decide.side_effect = RuntimeError("boom")
        run_charter_eval_case_task(case.id, self.user.id)
        case.refresh_from_db()
        # An LLM failure inside the loop terminates the run, not the task.
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.ERROR)


class CharterEvalApiTests(APITestCase):
    """CRUD + run/run-all, project-scoped and gated by the same manage roles as
    the rest of charter authoring (§10.3)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("evalapi")
        self.client.force_authenticate(self.user)
        self.charter = _charter(self.project, self.user)
        self.base = f"/api/v1/projects/{self.project.id}/agent-charters/{self.charter.id}/eval-cases/"

    def test_create_and_list_cases(self):
        response = self.client.post(
            self.base, {"name": "revenue is a number", "assert_operator": "contains", "assert_value": "$"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["last_status"], "unknown")

        listing = self.client.get(self.base)
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listing.data), 1)
        self.assertEqual(listing.data[0]["name"], "revenue is a number")

    def test_a_verdict_cannot_be_written_by_a_client(self):
        case = AgentCharterEvalCase.objects.create(charter=self.charter, assert_value="x")
        response = self.client.patch(f"{self.base}{case.id}/", {"last_status": "passed"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.UNKNOWN)

    @patch("apps.agents_studio.tasks.run_charter_eval_case_task.delay")
    def test_run_dispatches_the_case(self, mock_delay):
        case = AgentCharterEvalCase.objects.create(charter=self.charter, assert_value="x")
        response = self.client.post(f"{self.base}{case.id}/run/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        mock_delay.assert_called_once_with(case.id, self.user.id)
        case.refresh_from_db()
        self.assertEqual(case.last_status, AgentCharterEvalCase.Status.RUNNING)

    @patch("apps.agents_studio.tasks.run_charter_eval_case_task.delay")
    def test_run_all_replays_the_whole_suite(self, mock_delay):
        first = AgentCharterEvalCase.objects.create(charter=self.charter, assert_value="a")
        second = AgentCharterEvalCase.objects.create(charter=self.charter, assert_value="b")
        response = self.client.post(f"{self.base}run-all/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data), 2)
        self.assertEqual(
            sorted(c.args[0] for c in mock_delay.call_args_list), sorted([first.id, second.id])
        )

    @patch("apps.agents_studio.tasks.run_charter_eval_case_task.delay")
    def test_the_suite_is_refused_when_the_period_budget_is_exhausted(self, mock_delay):
        """Admission control (§10.4) applies to the harness too — otherwise a
        suite could spend past the very ceiling it is meant to run under."""
        AgentCharterEvalCase.objects.create(charter=self.charter, assert_value="a")
        self.charter.period_max_cost_usd = 0.01
        self.charter.save(update_fields=["period_max_cost_usd"])
        prior = WorkflowRun.objects.create(
            kind=WorkflowRun.Kind.AUTONOMOUS, charter_version=self.charter.versions.first()
        )
        LLMCallLog.objects.create(
            project=self.project, task_name="x", provider=LLMProviderConfig.Provider.CLAUDE,
            scope_type=LLMCallLog.ScopeType.AGENT_AUTONOMOUS, workflow_run_id=prior.id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=100000, completion_tokens=100000,
        )

        response = self.client.post(f"{self.base}run-all/")

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data["code"], "period_budget_exhausted")
        mock_delay.assert_not_called()

    def test_cases_are_scoped_to_their_project(self):
        _, other_user, other_project = make_project("otherevalapi")
        self.client.force_authenticate(other_user)
        response = self.client.get(
            f"/api/v1/projects/{other_project.id}/agent-charters/{self.charter.id}/eval-cases/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
