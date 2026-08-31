"""Tests for plan -> WorkflowDefinition rendering (AUTONOMOUS_AGENT.md)."""

from django.test import TestCase

from apps.agents_studio.models import WorkflowDefinition, WorkflowNode
from apps.agents_studio.serializers import WorkflowGraphSaveSerializer
from apps.agents_workspace.tests import make_project

from .render import create_proposed_workflow, plan_to_graph

_PLAN = {
    "reasoning": "read then filter then answer",
    "steps": [
        {"intent": "Load catalog", "tool": "catalog_data", "args": {"groups": ["tables"]},
         "expected_output_kind": "catalog_data", "why": "context"},
        {"intent": "Keep sales tables", "tool": "filter_relevant_items", "args": {"keywords": ["sales"]},
         "expected_output_kind": "filter_relevant_items", "why": "narrow"},
        {"intent": "Answer", "tool": "get_answer", "args": {"prompt": "Summarize"},
         "expected_output_kind": "get_answer", "why": "produce"},
    ],
    "unknowns": [],
    "confidence": 0.6,
}


class PlanToGraphTests(TestCase):
    def test_produces_a_trigger_plus_one_node_per_step_wired_sequentially(self):
        nodes, edges = plan_to_graph(_PLAN)
        self.assertEqual(len(nodes), 4)  # trigger + 3 steps
        self.assertEqual(nodes[0]["node_type"], WorkflowNode.NodeType.PROMPT)
        self.assertEqual(len(edges), 3)
        # Sequential chain: trigger -> step1 -> step2 -> step3
        chain = [(e["source_client_id"], e["target_client_id"]) for e in edges]
        self.assertEqual(chain, [("trigger", "step1"), ("step1", "step2"), ("step2", "step3")])

    def test_filter_step_is_wired_to_the_previous_node(self):
        nodes, _ = plan_to_graph(_PLAN)
        filter_node = next(n for n in nodes if n["node_type"] == WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS)
        # Its source points at the catalog_data node just before it.
        self.assertEqual(filter_node["config"]["source"]["nodeType"], WorkflowNode.NodeType.CATALOG_DATA)
        self.assertEqual(filter_node["config"]["source"]["label"], "Load catalog")
        self.assertEqual(filter_node["config"]["keywords"], ["sales"])

    def test_generated_graph_passes_the_save_serializer(self):
        # The strongest guarantee: a rendered plan is a valid, saveable graph —
        # a plan can never produce a shape the engine/validator would reject.
        nodes, edges = plan_to_graph(_PLAN)
        serializer = WorkflowGraphSaveSerializer(data={"nodes": nodes, "edges": edges})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_duplicate_intents_get_unique_labels(self):
        plan = {"steps": [
            {"intent": "Answer", "tool": "get_answer", "args": {}, "expected_output_kind": "get_answer"},
            {"intent": "Answer", "tool": "get_answer", "args": {}, "expected_output_kind": "get_answer"},
        ]}
        nodes, _ = plan_to_graph(plan)
        labels = [n["label"] for n in nodes if n["client_id"].startswith("step")]
        self.assertEqual(len(set(labels)), 2)


class CreateProposedWorkflowTests(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("render")

    def test_creates_a_draft_with_provenance_and_a_real_graph(self):
        workflow = create_proposed_workflow(self.project, "Summarize revenue", _PLAN, self.user)
        self.assertEqual(workflow.status, WorkflowDefinition.Status.DRAFT)
        self.assertTrue(workflow.is_agent_generated)
        self.assertEqual(workflow.generated_from_objective, "Summarize revenue")
        self.assertEqual(workflow.generated_plan, _PLAN)
        self.assertEqual(workflow.nodes.count(), 4)
        self.assertEqual(workflow.edges.count(), 3)

    def test_name_collisions_are_disambiguated(self):
        w1 = create_proposed_workflow(self.project, "Same objective here", _PLAN, self.user)
        w2 = create_proposed_workflow(self.project, "Same objective here", _PLAN, self.user)
        self.assertNotEqual(w1.name, w2.name)
