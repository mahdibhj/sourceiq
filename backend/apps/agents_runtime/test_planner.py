"""Tests for the planner (AUTONOMOUS_AGENT.md)."""

from unittest.mock import patch

from django.test import TestCase

from apps.agents_workspace.tests import make_project
from apps.llm.client import LLMError

from . import tools
from .planner import PlanError, plan


class PlannerTests(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("planner")
        self.granted = tools.default_read_only_slugs()

    def _plan(self, objective="Summarize revenue"):
        return plan(
            objective=objective,
            perception="sales.orders(id:int*, amount:decimal)",
            granted_tools=self.granted,
            project=self.project,
            triggered_by=self.user,
        )

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_valid_plan_is_normalized(self, mock_generate):
        mock_generate.return_value = {
            "reasoning": "read then answer",
            "steps": [
                {"intent": "load orders", "tool": "catalog_data", "args": {"groups": ["tables"]},
                 "expected_output_kind": "catalog_data", "why": "context"},
                {"intent": "answer", "tool": "get_answer", "args": {"prompt": "Sum amount"},
                 "expected_output_kind": "get_answer", "why": "produce the answer"},
            ],
            "unknowns": ["which table holds revenue"],
            "confidence": 0.7,
        }
        result = self._plan()
        self.assertEqual(len(result["steps"]), 2)
        self.assertEqual(result["steps"][0]["tool"], "catalog_data")
        self.assertEqual(result["confidence"], 0.7)
        self.assertEqual(result["unknowns"], ["which table holds revenue"])

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_ungranted_tool_is_rejected(self, mock_generate):
        # http_tool is a WRITE tool, not in the read-only default grant.
        mock_generate.return_value = {
            "steps": [{"tool": "http_tool", "args": {}, "expected_output_kind": "http_tool"}]
        }
        with self.assertRaises(PlanError):
            self._plan()

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_unknown_output_kind_is_rejected(self, mock_generate):
        mock_generate.return_value = {
            "steps": [{"tool": "get_answer", "args": {}, "expected_output_kind": "not_a_kind"}]
        }
        with self.assertRaises(PlanError):
            self._plan()

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_empty_steps_is_rejected(self, mock_generate):
        mock_generate.return_value = {"steps": []}
        with self.assertRaises(PlanError):
            self._plan()

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_non_object_result_is_rejected(self, mock_generate):
        mock_generate.return_value = ["not", "a", "dict"]
        with self.assertRaises(PlanError):
            self._plan()

    def test_empty_objective_is_rejected_without_calling_the_llm(self):
        with patch("apps.agents_runtime.planner.generate_structured") as mock_generate:
            with self.assertRaises(PlanError):
                self._plan(objective="   ")
            mock_generate.assert_not_called()

    def test_no_granted_tools_is_rejected(self):
        with self.assertRaises(PlanError):
            plan(objective="x", perception="", granted_tools=[], project=self.project)

    @patch("apps.agents_runtime.planner.generate_structured")
    def test_llm_error_propagates(self, mock_generate):
        mock_generate.side_effect = LLMError("no provider")
        with self.assertRaises(LLMError):
            self._plan()
