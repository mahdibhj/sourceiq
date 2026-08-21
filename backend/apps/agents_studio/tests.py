from unittest.mock import patch

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import SimpleTestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.llm.client import LLMError
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .dag import find_cycle, find_workflow_call_cycle, is_descendant_of, repeat_until_back_edges
from .graph_rules import validate_graph_shapes
from .models import WorkflowDefinition, WorkflowEdge, WorkflowNode


def make_project(prefix="acme", role=UserProjectRole.Role.ARCHITECT):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    user = User.objects.create_user(username=f"{prefix}user", email=f"{prefix}user@example.com", password="pw123456789")
    OrganizationMembership.objects.create(user=user, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=user)
    UserProjectRole.objects.create(user=user, project=project, role=role)
    return org, user, project


class DagCycleDetectionTests(APITestCase):
    def test_linear_chain_is_acyclic(self):
        self.assertIsNone(find_cycle(["a", "b", "c"], [("a", "b"), ("b", "c")]))

    def test_branch_is_acyclic(self):
        self.assertIsNone(find_cycle(["a", "b", "c"], [("a", "b"), ("a", "c")]))

    def test_direct_cycle_is_detected(self):
        cycle = find_cycle(["a", "b"], [("a", "b"), ("b", "a")])
        self.assertEqual(cycle, ["a", "b", "a"])

    def test_indirect_cycle_is_detected(self):
        cycle = find_cycle(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
        self.assertIsNotNone(cycle)
        self.assertEqual(cycle[0], cycle[-1])

    def test_disconnected_nodes_are_fine(self):
        self.assertIsNone(find_cycle(["a", "b", "c"], [("a", "b")]))


class RepeatUntilBackEdgeTests(APITestCase):
    """The one cycle a graph is allowed to contain: a `loop_body`
    edge from a node inside a `repeat_until` back to that same
    `repeat_until`. Everything else stays rejected."""

    NODE_TYPES = {"loop": "repeat_until", "body": "get_answer", "other": "get_answer"}
    PARENTS = {"loop": None, "body": "loop", "other": None}

    def test_a_real_back_edge_is_recognised(self):
        back_edges = repeat_until_back_edges(
            self.NODE_TYPES, self.PARENTS, [("body", "loop", "loop_body")]
        )
        self.assertEqual(back_edges, {("body", "loop")})

    def test_a_body_node_nested_through_a_group_still_counts(self):
        node_types = {"loop": "repeat_until", "grp": "group", "body": "get_answer"}
        parents = {"loop": None, "grp": "loop", "body": "grp"}
        self.assertEqual(
            repeat_until_back_edges(node_types, parents, [("body", "loop", "loop_body")]),
            {("body", "loop")},
        )

    def test_a_loop_body_edge_from_outside_the_loop_is_not_a_back_edge(self):
        self.assertEqual(
            repeat_until_back_edges(self.NODE_TYPES, self.PARENTS, [("other", "loop", "loop_body")]), set()
        )

    def test_a_loop_body_edge_to_a_non_repeat_until_is_not_a_back_edge(self):
        self.assertEqual(
            repeat_until_back_edges(self.NODE_TYPES, self.PARENTS, [("body", "other", "loop_body")]), set()
        )

    def test_a_default_edge_is_never_a_back_edge(self):
        self.assertEqual(
            repeat_until_back_edges(self.NODE_TYPES, self.PARENTS, [("body", "loop", "default")]), set()
        )

    def test_a_self_referential_parent_chain_terminates(self):
        # A save may propose a malformed chain before validation rejects it —
        # this must not spin.
        self.assertFalse(is_descendant_of("a", "loop", {"a": "b", "b": "a"}))

    def test_is_descendant_of_walks_several_levels(self):
        self.assertTrue(is_descendant_of("c", "a", {"c": "b", "b": "a", "a": None}))
        self.assertFalse(is_descendant_of("a", "c", {"c": "b", "b": "a", "a": None}))


class WorkflowCallCycleTests(APITestCase):
    """Cross-workflow cycle detection for call_agent: workflow A
    calling B calling A (or A calling itself) is rejected at save."""

    def test_a_simple_call_chain_is_acyclic(self):
        # A→B, saving B→C: no cycle.
        self.assertIsNone(find_workflow_call_cycle(2, [3], [(1, 2)]))

    def test_a_self_call_is_a_cycle(self):
        cycle = find_workflow_call_cycle(1, [1], [])
        self.assertIsNotNone(cycle)
        self.assertEqual(cycle[0], cycle[-1])

    def test_a_two_workflow_loop_is_a_cycle(self):
        # B already calls A; now saving A→B closes the loop.
        cycle = find_workflow_call_cycle(1, [2], [(2, 1)])
        self.assertIsNotNone(cycle)

    def test_an_indirect_loop_is_a_cycle(self):
        # B→C and C→A exist; saving A→B closes A→B→C→A.
        cycle = find_workflow_call_cycle(1, [2], [(2, 3), (3, 1)])
        self.assertIsNotNone(cycle)

    def test_no_proposed_targets_is_acyclic(self):
        self.assertIsNone(find_workflow_call_cycle(1, [], [(2, 3)]))


class GraphShapeValidationTests(SimpleTestCase):
    """The compiler-only structural rules, validated on a proposed
    payload (pure, no DB). Each rule is what the LangGraph engine would
    otherwise only reject at run time."""

    def _n(self, cid, node_type, parent=None, config=None):
        return {"client_id": cid, "node_type": node_type, "config": config or {}, "parent_client_id": parent}

    def _e(self, src, tgt, edge_type="default"):
        return {"source_client_id": src, "target_client_id": tgt, "edge_type": edge_type}

    def test_a_clean_graph_has_no_problems(self):
        nodes = [self._n("p", "prompt"), self._n("g", "get_answer")]
        edges = [self._e("p", "g")]
        self.assertEqual(validate_graph_shapes(nodes, edges), [])

    def test_if_condition_child_with_outgoing_edge_is_a_problem(self):
        # The "stuck at the beginning" shape seen on a real workflow.
        nodes = [
            self._n("p", "prompt"),
            self._n("if", "if_condition"),
            self._n("child", "get_answer", parent="if"),
            self._n("after", "json_extraction"),
        ]
        edges = [self._e("p", "if"), self._e("child", "after")]
        codes = {p.code for p in validate_graph_shapes(nodes, edges)}
        self.assertIn("if_child_has_outgoing_edge", codes)

    def test_condition_edge_from_a_non_if_node_is_a_problem(self):
        nodes = [self._n("p", "prompt"), self._n("g", "get_answer")]
        edges = [self._e("p", "g", edge_type="condition_true")]
        codes = {p.code for p in validate_graph_shapes(nodes, edges)}
        self.assertIn("condition_edge_not_from_if", codes)

    def test_for_each_with_a_non_default_outgoing_edge_is_a_problem(self):
        nodes = [self._n("p", "prompt"), self._n("fe", "for_each"), self._n("g", "get_answer")]
        edges = [self._e("p", "fe"), self._e("fe", "g", edge_type="on_success")]
        codes = {p.code for p in validate_graph_shapes(nodes, edges)}
        self.assertIn("for_each_non_default_outgoing", codes)

    def test_repeat_until_missing_max_iterations_is_a_problem(self):
        nodes = [
            self._n("p", "prompt"),
            self._n("ru", "repeat_until", config={}),
            self._n("body", "get_answer", parent="ru"),
        ]
        edges = [self._e("p", "ru"), self._e("ru", "body"), self._e("body", "ru", edge_type="loop_body")]
        codes = {p.code for p in validate_graph_shapes(nodes, edges)}
        self.assertIn("repeat_until_bad_max_iterations", codes)

    def test_repeat_until_back_edge_from_a_non_get_answer_is_a_problem(self):
        nodes = [
            self._n("p", "prompt"),
            self._n("ru", "repeat_until", config={"max_iterations": 3}),
            self._n("body", "custom_input", parent="ru"),
        ]
        edges = [self._e("p", "ru"), self._e("ru", "body"), self._e("body", "ru", edge_type="loop_body")]
        codes = {p.code for p in validate_graph_shapes(nodes, edges)}
        self.assertIn("repeat_until_back_edge_not_get_answer", codes)

    def test_a_valid_repeat_until_has_no_problems(self):
        nodes = [
            self._n("p", "prompt"),
            self._n("ru", "repeat_until", config={"max_iterations": 3}),
            self._n("body", "get_answer", parent="ru"),
        ]
        edges = [self._e("p", "ru"), self._e("ru", "body"), self._e("body", "ru", edge_type="loop_body")]
        self.assertEqual(validate_graph_shapes(nodes, edges), [])


class WorkflowTestRunApiTests(APITestCase):
    """The Studio Test Run endpoint: runs the saved graph on a
    hidden test session and dispatches the same engine task as a real chat."""

    def setUp(self):
        from apps.agents_workspace.tests import make_datasource

        self.org, self.user, self.project = make_project("testrun")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="TR", created_by=self.user)
        WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.PROMPT)
        self.datasource = make_datasource(self.project, self.user)
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/test-run/"

    @patch("apps.agents_workspace.tasks.run_get_answers_for_message_task.delay")
    def test_test_run_creates_a_hidden_test_session_and_dispatches(self, mock_delay):
        from apps.agents_workspace.models import AgentChatSession

        response = self.client.post(self.url, {"input": "hello", "datasource_id": self.datasource.id}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        session = AgentChatSession.objects.get(id=response.data["session_id"])
        self.assertTrue(session.is_test)
        self.assertEqual(session.engine_version, AgentChatSession.EngineVersion.LANGGRAPH)
        mock_delay.assert_called_once()
        # Reusing: a second test run uses the same test session.
        r2 = self.client.post(self.url, {"input": "again", "datasource_id": self.datasource.id}, format="json")
        self.assertEqual(r2.data["session_id"], session.id)
        self.assertEqual(AgentChatSession.objects.filter(workflow=self.workflow, is_test=True).count(), 1)

    def test_test_run_requires_input_and_a_project_datasource(self):
        r1 = self.client.post(self.url, {"input": "", "datasource_id": self.datasource.id}, format="json")
        self.assertEqual(r1.status_code, status.HTTP_400_BAD_REQUEST)
        r2 = self.client.post(self.url, {"input": "hi", "datasource_id": 999999}, format="json")
        self.assertEqual(r2.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_test_session_is_hidden_from_the_workspace_session_list(self):
        from apps.agents_workspace.models import AgentChatSession

        AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user, is_test=True
        )
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agents-workspace/sessions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data, [])


class WorkflowRunTraceApiTests(APITestCase):
    """The run trace: per node (and per iteration) status/timing
    plus the real prompt/answer/query/result from the caches."""

    def setUp(self):
        from apps.agents_workspace.models import AgentChatMessage, AgentChatSession
        from apps.agents_workspace.tests import make_datasource

        self.org, self.user, self.project = make_project("trace")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Trace WF", created_by=self.user)
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user, is_test=True
        )
        self.message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")

    def test_trace_joins_node_runs_with_their_cached_prompt_and_answer(self):
        from apps.agents_runtime.models import WorkflowNodeRun, WorkflowRun
        from apps.agents_workspace.models import AgentChatMessageGetAnswer

        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Answer"
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session, message=self.message)
        WorkflowNodeRun.objects.create(
            run=run, node_label="Answer", node_type=WorkflowNode.NodeType.GET_ANSWER,
            status=WorkflowNodeRun.Status.COMPLETED,
        )
        AgentChatMessageGetAnswer.objects.create(
            message=self.message, node_id=node.id, loop_index=None, prompt="the real prompt", answer={"x": 1}, error=""
        )

        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/runs/{run.id}/trace/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["run"]["status"], WorkflowRun.Status.RUNNING)
        entry = response.data["nodes"][0]
        self.assertEqual(entry["node_label"], "Answer")
        self.assertEqual(entry["prompt"], "the real prompt")
        self.assertEqual(entry["answer"], {"x": 1})

    def test_trace_404s_for_a_run_of_another_workflow(self):
        from apps.agents_runtime.models import WorkflowRun

        other = WorkflowDefinition.objects.create(project=self.project, name="Other", created_by=self.user)
        run = WorkflowRun.objects.create(workflow=other, session=self.session, message=self.message)
        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/runs/{run.id}/trace/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_runs_list_returns_this_workflows_runs_with_a_status_summary(self):
        # Observability: recent runs + status counts.
        from apps.agents_runtime.models import WorkflowNodeRun, WorkflowRun

        r1 = WorkflowRun.objects.create(
            workflow=self.workflow, session=self.session, message=self.message, status=WorkflowRun.Status.COMPLETED
        )
        WorkflowNodeRun.objects.create(run=r1, node_label="A", node_type="get_answer", status="completed")
        WorkflowRun.objects.create(
            workflow=self.workflow, session=self.session, message=self.message, status=WorkflowRun.Status.FAILED
        )
        # A run of a different workflow must not leak in.
        other = WorkflowDefinition.objects.create(project=self.project, name="Other", created_by=self.user)
        WorkflowRun.objects.create(workflow=other, session=self.session, message=self.message)

        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/runs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["summary"]["total"], 2)
        self.assertEqual(response.data["summary"]["completed"], 1)
        self.assertEqual(response.data["summary"]["failed"], 1)
        ids = [r["id"] for r in response.data["runs"]]
        self.assertEqual(ids, [r1.id + 1, r1.id])  # newest first
        completed_run = next(r for r in response.data["runs"] if r["id"] == r1.id)
        self.assertEqual(completed_run["node_count"], 1)
        self.assertTrue(completed_run["is_test"])


class AgentTestCaseApiTests(APITestCase):
    """CRUD + run of an agent's evaluation cases, and the verdict
    evaluation (pass/fail against the final reply)."""

    def setUp(self):
        from apps.agents_workspace.tests import make_datasource

        self.org, self.user, self.project = make_project("evalcase")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Eval WF", created_by=self.user)
        self.datasource = make_datasource(self.project, self.user)
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/test-cases/"

    def test_create_list_and_delete_a_test_case(self):
        payload = {
            "name": "revenue",
            "input": "How did revenue do?",
            "datasource": self.datasource.id,
            "assert_operator": "contains",
            "assert_value": "revenue",
        }
        create = self.client.post(self.url, payload, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED, create.data)
        tc_id = create.data["id"]
        self.assertEqual(create.data["last_status"], "unknown")

        listing = self.client.get(self.url)
        self.assertEqual(len(listing.data), 1)

        delete = self.client.delete(f"{self.url}{tc_id}/")
        self.assertEqual(delete.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.client.get(self.url).data, [])

    def test_create_rejects_a_datasource_from_another_project(self):
        from apps.agents_workspace.tests import make_datasource

        _, other_user, other_project = make_project("otherproj2")
        foreign_ds = make_datasource(other_project, other_user)
        response = self.client.post(
            self.url,
            {"input": "x", "datasource": foreign_ds.id, "assert_operator": "contains", "assert_value": "y"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.agents_studio.tasks.run_agent_test_case_task.delay")
    def test_run_marks_running_and_dispatches(self, mock_delay):
        from .models import AgentTestCase

        tc = AgentTestCase.objects.create(
            workflow=self.workflow, datasource=self.datasource, input="hi",
            assert_operator="contains", assert_value="ok",
        )
        response = self.client.post(f"{self.url}{tc.id}/run/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["last_status"], "running")
        mock_delay.assert_called_once_with(tc.id)


class AgentTestCaseRunnerTests(TransactionTestCase):
    """The runner task itself — runs the agent and records pass/fail. Real
    TransactionTestCase for the checkpointer's own connection, like the engine
    tests."""

    serialized_rollback = True

    def setUp(self):
        from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project as ws_make_project

        _, self.user, self.project = ws_make_project("evalrunner")
        self.workflow = make_agent_workflow(self.project, name="Runner WF")
        self.datasource = make_datasource(self.project, self.user)
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _wire_final_answer(self):
        from apps.agents_studio.models import WorkflowEdge as Edge

        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Answer."}]}, "response_value": {"key": "summary"}},
        )
        Edge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=final, edge_type=Edge.EdgeType.DEFAULT)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_runner_records_passed_when_the_assertion_holds(self, mock_generate):
        from .models import AgentTestCase
        from .tasks import run_agent_test_case_task

        mock_generate.return_value = {"summary": "Revenue grew 12%."}
        self._wire_final_answer()
        tc = AgentTestCase.objects.create(
            workflow=self.workflow, datasource=self.datasource, input="go",
            assert_operator="contains", assert_value="Revenue",
        )
        run_agent_test_case_task(tc.id)
        tc.refresh_from_db()
        self.assertEqual(tc.last_status, AgentTestCase.Status.PASSED)
        self.assertEqual(tc.last_actual, "Revenue grew 12%.")
        self.assertIsNotNone(tc.last_run_at)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_runner_records_failed_when_the_assertion_does_not_hold(self, mock_generate):
        from .models import AgentTestCase
        from .tasks import run_agent_test_case_task

        mock_generate.return_value = {"summary": "Nothing relevant."}
        self._wire_final_answer()
        tc = AgentTestCase.objects.create(
            workflow=self.workflow, datasource=self.datasource, input="go",
            assert_operator="contains", assert_value="Revenue",
        )
        run_agent_test_case_task(tc.id)
        tc.refresh_from_db()
        self.assertEqual(tc.last_status, AgentTestCase.Status.FAILED)


class WorkflowDefinitionApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("wfdef")
        self.client.force_authenticate(self.user)

    def test_create_and_list_workflow(self):
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/agent-workflows/",
            {"name": "My workflow", "description": "Test"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(WorkflowDefinition.objects.count(), 1)
        workflow = WorkflowDefinition.objects.get()
        self.assertEqual(workflow.project, self.project)
        self.assertEqual(workflow.created_by, self.user)

        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-workflows/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_viewer_cannot_create_workflow(self):
        _, viewer, project = make_project("wfviewer", role=UserProjectRole.Role.VIEWER)
        self.client.force_authenticate(viewer)
        response = self.client.post(
            f"/api/v1/projects/{project.id}/agent-workflows/", {"name": "Nope"}
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_non_org_member_gets_404(self):
        outsider = User.objects.create_user(username="outsider", email="outsider@example.com", password="pw123456789")
        self.client.force_authenticate(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-workflows/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_workflow(self):
        workflow = WorkflowDefinition.objects.create(project=self.project, name="Doomed", created_by=self.user)
        response = self.client.delete(f"/api/v1/agent-workflows/{workflow.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(WorkflowDefinition.objects.filter(pk=workflow.id).exists())

    def test_delete_surfaces_a_real_message_on_integrity_error(self):
        # The incident this guards against: an orphaned table
        # with a non-cascading FK made a real delete blow up with a raw
        # Postgres IntegrityError, which fell through to Django's HTML debug
        # page instead of the `{"detail": ...}` JSON every other error path
        # here returns — the frontend then had nothing but "Request failed."
        # to show. That stray table is gone now, but this pins the
        # view-level safety net (WorkflowDeleteConflict in views.py) against
        # any *other* FK someone adds later without CASCADE.
        workflow = WorkflowDefinition.objects.create(project=self.project, name="Doomed", created_by=self.user)
        with patch.object(WorkflowDefinition, "delete", side_effect=IntegrityError("violates foreign key constraint")):
            response = self.client.delete(f"/api/v1/agent-workflows/{workflow.id}/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("detail", response.data)
        self.assertNotEqual(response.data["detail"], "Request failed.")
        self.assertTrue(WorkflowDefinition.objects.filter(pk=workflow.id).exists())


class WorkflowGraphSaveApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("wfgraph")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Graph test", created_by=self.user)
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/graph/"

    def test_save_valid_linear_chain(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT, "label": "Start"},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CATALOG_DATA, "label": "Narrate"},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2", "edge_type": WorkflowEdge.EdgeType.DEFAULT},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data["nodes"]), 2)
        self.assertEqual(len(response.data["edges"]), 1)
        self.assertEqual(WorkflowNode.objects.filter(workflow=self.workflow).count(), 2)
        self.assertEqual(WorkflowEdge.objects.count(), 1)

    def test_save_reassigns_real_ids_on_every_save(self):
        # A save deletes and recreates every node — real ids are reassigned
        # every time, even for a node nothing changed about. Get Answer's
        # Prompt Builder "workflow_input" steps reference nodes by
        # (nodeType, nodeLabel) rather than id specifically because of this
        # (AGENT_BUILDER.md) — this test just documents that the id churn
        # is real, not theoretical.
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT, "label": "Start"},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CATALOG_DATA, "label": "Narrate"},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2", "edge_type": WorkflowEdge.EdgeType.DEFAULT},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        first_ids = {node["id"] for node in response.data["nodes"]}

        second_response = self.client.put(self.url, payload, format="json")
        self.assertEqual(second_response.status_code, status.HTTP_200_OK, second_response.data)
        second_ids = {node["id"] for node in second_response.data["nodes"]}
        self.assertTrue(first_ids.isdisjoint(second_ids))

    def test_save_valid_branch_on_success_on_failure(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CHUNK_INPUT},
                {"client_id": "n3", "node_type": WorkflowNode.NodeType.PROMPT, "label": "Notify failure"},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2", "edge_type": WorkflowEdge.EdgeType.ON_SUCCESS},
                {"source_client_id": "n1", "target_client_id": "n3", "edge_type": WorkflowEdge.EdgeType.ON_FAILURE},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(WorkflowEdge.objects.count(), 2)

    def test_save_rejects_cycle(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CATALOG_DATA},
                {"client_id": "n3", "node_type": WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2"},
                {"source_client_id": "n2", "target_client_id": "n3"},
                {"source_client_id": "n3", "target_client_id": "n1"},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_save_accepts_a_repeat_until_back_edge(self):
        # The one intended cycle — a graph shaped exactly like the
        # compiler's own loop must be *savable*, which it wasn't before the
        # DAG guard learned about repeat_until.
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "loop", "node_type": WorkflowNode.NodeType.REPEAT_UNTIL, "label": "Until good",
                 "config": {"max_iterations": 5, "repeat_condition": {"operator": "equals", "value": "ok"}}},
                {"client_id": "body", "node_type": WorkflowNode.NodeType.GET_ANSWER, "label": "Attempt",
                 "parent_client_id": "loop"},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "loop"},
                {"source_client_id": "loop", "target_client_id": "body"},
                {"source_client_id": "body", "target_client_id": "loop",
                 "edge_type": WorkflowEdge.EdgeType.LOOP_BODY},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(WorkflowEdge.objects.filter(edge_type=WorkflowEdge.EdgeType.LOOP_BODY).count(), 1)

    def test_save_rejects_a_loop_body_edge_that_isnt_a_back_edge(self):
        # Narrowed by exactly one shape — a loop_body edge between two
        # ordinary nodes gets its own precise message, not a confusing
        # "cycle detected" (there isn't even a cycle here).
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.GET_ANSWER},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2",
                 "edge_type": WorkflowEdge.EdgeType.LOOP_BODY},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Repeat Until", str(response.data))
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_save_still_rejects_a_cycle_that_merely_involves_a_repeat_until(self):
        # A default-edge cycle through a repeat_until is *not* a back-edge —
        # the narrowing is the loop_body shape, not "anything near a loop".
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "loop", "node_type": WorkflowNode.NodeType.REPEAT_UNTIL,
                 "config": {"max_iterations": 3}},
                {"client_id": "n3", "node_type": WorkflowNode.NodeType.GET_ANSWER},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "loop"},
                {"source_client_id": "loop", "target_client_id": "n3"},
                {"source_client_id": "n3", "target_client_id": "loop"},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("DAG", str(response.data))

    def test_save_rejects_self_loop(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT}],
            "edges": [{"source_client_id": "n1", "target_client_id": "n1"}],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_save_accepts_a_call_agent_targeting_another_workflow_in_the_project(self):
        # A call_agent pointing at a sibling agent in the same project.
        target = WorkflowDefinition.objects.create(project=self.project, name="Sub agent", created_by=self.user)
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "call", "node_type": WorkflowNode.NodeType.CALL_AGENT,
                 "config": {"target_workflow_id": target.id}},
            ],
            "edges": [{"source_client_id": "n1", "target_client_id": "call"}],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_save_rejects_a_call_agent_targeting_another_project(self):
        _, other_user, other_project = make_project("otherproj")
        foreign = WorkflowDefinition.objects.create(project=other_project, name="Foreign", created_by=other_user)
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "call", "node_type": WorkflowNode.NodeType.CALL_AGENT,
                 "config": {"target_workflow_id": foreign.id}},
            ],
            "edges": [{"source_client_id": "n1", "target_client_id": "call"}],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.filter(workflow=self.workflow).count(), 0)

    def test_validate_endpoint_returns_problems_without_persisting(self):
        # POST .../graph/validate/ returns the warn-only
        # shape problems (with node_client_id for click-to-focus), never saves.
        payload = {
            "nodes": [
                {"client_id": "p", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "if", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.GET_ANSWER, "parent_client_id": "if"},
                {"client_id": "after", "node_type": WorkflowNode.NodeType.JSON_EXTRACTION},
            ],
            "edges": [
                {"source_client_id": "p", "target_client_id": "if"},
                {"source_client_id": "child", "target_client_id": "after"},
            ],
        }
        response = self.client.post(f"{self.url}validate/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        codes = {p["code"] for p in response.data["problems"]}
        self.assertIn("if_child_has_outgoing_edge", codes)
        problem = next(p for p in response.data["problems"] if p["code"] == "if_child_has_outgoing_edge")
        self.assertEqual(problem["node_client_id"], "child")
        # Nothing was persisted.
        self.assertEqual(WorkflowNode.objects.filter(workflow=self.workflow).count(), 0)

    def test_validate_endpoint_returns_empty_for_a_clean_graph(self):
        payload = {
            "nodes": [
                {"client_id": "p", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "g", "node_type": WorkflowNode.NodeType.GET_ANSWER},
            ],
            "edges": [{"source_client_id": "p", "target_client_id": "g"}],
        }
        response = self.client.post(f"{self.url}validate/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["problems"], [])

    def test_save_still_allows_an_incomplete_shape_the_validator_only_warns_about(self):
        # Graph validation is warn-not-block: a graph the compiler can't run
        # yet (an If child with its own outgoing edge) must
        # still SAVE (incremental building), and is surfaced as a warning by the
        # validate flow, not refused here.
        payload = {
            "nodes": [
                {"client_id": "p", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "if", "node_type": WorkflowNode.NodeType.IF_CONDITION,
                 "config": {"success_condition": {"operator": "equals", "value": "ok"}}},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.GET_ANSWER, "parent_client_id": "if"},
                {"client_id": "after", "node_type": WorkflowNode.NodeType.JSON_EXTRACTION},
            ],
            "edges": [
                {"source_client_id": "p", "target_client_id": "if"},
                {"source_client_id": "child", "target_client_id": "after"},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_save_rejects_a_call_agent_that_would_loop_between_workflows(self):
        # The other workflow already calls this one; saving this one calling
        # back closes A→B→A.
        other = WorkflowDefinition.objects.create(project=self.project, name="B", created_by=self.user)
        WorkflowNode.objects.create(
            workflow=other, node_type=WorkflowNode.NodeType.CALL_AGENT,
            config={"target_workflow_id": self.workflow.id},
        )
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "call", "node_type": WorkflowNode.NodeType.CALL_AGENT,
                 "config": {"target_workflow_id": other.id}},
            ],
            "edges": [{"source_client_id": "n1", "target_client_id": "call"}],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("loop between workflows", str(response.data))

    def test_save_rejects_unknown_client_id(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT}],
            "edges": [{"source_client_id": "n1", "target_client_id": "ghost"}],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_save_rejects_duplicate_client_id(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.CATALOG_DATA},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_save_rejects_duplicate_edge(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CATALOG_DATA},
            ],
            "edges": [
                {"source_client_id": "n1", "target_client_id": "n2", "edge_type": WorkflowEdge.EdgeType.DEFAULT},
                {"source_client_id": "n1", "target_client_id": "n2", "edge_type": WorkflowEdge.EdgeType.DEFAULT},
            ],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_second_save_fully_replaces_first(self):
        first_payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.CATALOG_DATA},
            ],
            "edges": [{"source_client_id": "n1", "target_client_id": "n2"}],
        }
        self.client.put(self.url, first_payload, format="json")
        self.assertEqual(WorkflowNode.objects.count(), 2)

        second_payload = {
            "nodes": [{"client_id": "only", "node_type": WorkflowNode.NodeType.PROMPT}],
            "edges": [],
        }
        response = self.client.put(self.url, second_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(WorkflowNode.objects.filter(workflow=self.workflow).count(), 1)
        self.assertEqual(WorkflowEdge.objects.count(), 0)

    def test_get_graph_reflects_saved_state(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT, "position_x": 12.5, "position_y": 7}],
            "edges": [],
        }
        self.client.put(self.url, payload, format="json")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["nodes"]), 1)
        self.assertEqual(response.data["nodes"][0]["position_x"], 12.5)

    def test_save_persists_group_nesting(self):
        payload = {
            "nodes": [
                # Child listed before its group on purpose — the view's
                # second parent-linking pass must not depend on ordering.
                {"client_id": "child", "node_type": WorkflowNode.NodeType.PROMPT, "parent_client_id": "grp"},
                {"client_id": "grp", "node_type": WorkflowNode.NodeType.GROUP},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        child = WorkflowNode.objects.get(workflow=self.workflow, node_type=WorkflowNode.NodeType.PROMPT)
        group = WorkflowNode.objects.get(workflow=self.workflow, node_type=WorkflowNode.NodeType.GROUP)
        self.assertEqual(child.parent_node_id, group.id)

        by_client_id = {n["node_type"]: n["parent_node"] for n in response.data["nodes"]}
        self.assertEqual(by_client_id[WorkflowNode.NodeType.PROMPT], group.id)
        self.assertIsNone(by_client_id[WorkflowNode.NodeType.GROUP])

    def test_save_rejects_unknown_parent_client_id(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT, "parent_client_id": "ghost"}],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_save_rejects_self_parent(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.GROUP, "parent_client_id": "n1"}],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_save_allows_if_condition_with_single_get_answer_child(self):
        payload = {
            "nodes": [
                {"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.GET_ANSWER, "parent_client_id": "cond"},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        child = WorkflowNode.objects.get(workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER)
        cond = WorkflowNode.objects.get(workflow=self.workflow, node_type=WorkflowNode.NodeType.IF_CONDITION)
        self.assertEqual(child.parent_node_id, cond.id)

    def test_save_allows_if_condition_with_single_execute_query_child(self):
        payload = {
            "nodes": [
                {"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.EXECUTE_QUERY, "parent_client_id": "cond"},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_save_allows_if_condition_with_no_children(self):
        payload = {
            "nodes": [{"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION}],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_save_rejects_if_condition_with_two_children(self):
        payload = {
            "nodes": [
                {"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "c1", "node_type": WorkflowNode.NodeType.GET_ANSWER, "parent_client_id": "cond"},
                {"client_id": "c2", "node_type": WorkflowNode.NodeType.EXECUTE_QUERY, "parent_client_id": "cond"},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_save_rejects_if_condition_with_unsupported_child_type(self):
        payload = {
            "nodes": [
                {"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.PROMPT, "parent_client_id": "cond"},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)

    def test_save_rejects_container_nested_inside_if_condition(self):
        payload = {
            "nodes": [
                {"client_id": "cond", "node_type": WorkflowNode.NodeType.IF_CONDITION},
                {"client_id": "child", "node_type": WorkflowNode.NodeType.FOR_EACH, "parent_client_id": "cond"},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_save_allows_a_single_prompt_trigger(self):
        payload = {
            "nodes": [{"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT}],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_save_rejects_two_prompt_triggers(self):
        payload = {
            "nodes": [
                {"client_id": "n1", "node_type": WorkflowNode.NodeType.PROMPT},
                {"client_id": "n2", "node_type": WorkflowNode.NodeType.PROMPT},
            ],
            "edges": [],
        }
        response = self.client.put(self.url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkflowNode.objects.count(), 0)


class WorkflowNodeConfigSuggestionApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("wfassist")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Assist me")
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/suggest-node-config/"

    @patch("apps.agents_studio.config_suggester.generate_structured")
    def test_returns_ai_proposed_config_for_actions_node(self, mock_generate):
        mock_generate.return_value = {"question": "What is the total revenue?"}
        response = self.client.post(
            self.url,
            {"node_type": WorkflowNode.NodeType.GET_ANSWER, "config": {}, "prompt": "Ask for total revenue"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["config"], {"question": "What is the total revenue?"})
        mock_generate.assert_called_once()

    def test_rejects_non_actions_node_type(self):
        response = self.client.post(
            self.url,
            {"node_type": WorkflowNode.NodeType.PROMPT, "prompt": "Anything"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_container_node_type(self):
        response = self.client.post(
            self.url,
            {"node_type": WorkflowNode.NodeType.GROUP, "prompt": "Anything"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_blank_prompt(self):
        response = self.client.post(
            self.url,
            {"node_type": WorkflowNode.NodeType.GET_ANSWER, "prompt": ""},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.agents_studio.config_suggester.generate_structured")
    def test_llm_error_surfaces_as_bad_gateway(self, mock_generate):
        mock_generate.side_effect = LLMError("No active LLM provider configured for this project.")
        response = self.client.post(
            self.url,
            {"node_type": WorkflowNode.NodeType.EXECUTE_QUERY, "prompt": "Run a query"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(response.data["code"], "llm_error")

    def test_viewer_cannot_request_suggestion(self):
        _, viewer, project = make_project("wfassistviewer", role=UserProjectRole.Role.VIEWER)
        workflow = WorkflowDefinition.objects.create(project=project, name="Viewer workflow")
        self.client.force_authenticate(viewer)
        response = self.client.post(
            f"/api/v1/agent-workflows/{workflow.id}/suggest-node-config/",
            {"node_type": WorkflowNode.NodeType.GET_ANSWER, "prompt": "Anything"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class WorkflowNodeAnswerStructureSuggestionApiTests(APITestCase):
    """Covers Get Answer's "Chat with AI" under Answer Expected Structure
    (separate from the generic Config (JSON) affordance,
    WorkflowNodeConfigSuggestionApiTests above)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("wfstructassist")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Structure assist")
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/suggest-answer-structure/"

    @patch("apps.agents_studio.config_suggester.generate_structured")
    def test_returns_ai_proposed_structure(self, mock_generate):
        mock_generate.return_value = {"total_revenue": 1500000, "currency": "USD"}
        response = self.client.post(
            self.url,
            {"structure": {}, "prompt": "Draft a structure for total revenue in USD"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["structure"], {"total_revenue": 1500000, "currency": "USD"})
        mock_generate.assert_called_once()

    def test_rejects_blank_prompt(self):
        response = self.client.post(self.url, {"prompt": ""}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.agents_studio.config_suggester.generate_structured")
    def test_llm_error_surfaces_as_bad_gateway(self, mock_generate):
        mock_generate.side_effect = LLMError("No active LLM provider configured for this project.")
        response = self.client.post(self.url, {"prompt": "Draft something"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(response.data["code"], "llm_error")

    def test_viewer_cannot_request_suggestion(self):
        _, viewer, project = make_project("wfstructassistviewer", role=UserProjectRole.Role.VIEWER)
        workflow = WorkflowDefinition.objects.create(project=project, name="Viewer workflow")
        self.client.force_authenticate(viewer)
        response = self.client.post(
            f"/api/v1/agent-workflows/{workflow.id}/suggest-answer-structure/",
            {"prompt": "Anything"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class WorkflowDuplicateApiTests(APITestCase):
    def setUp(self):
        self.org, self.user, self.project = make_project("wfdup")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(
            project=self.project,
            name="Source workflow",
            description="Original description",
            status=WorkflowDefinition.Status.ACTIVE,
            created_by=self.user,
        )
        # A group with a nested child plus an edge to a sibling — exercises
        # both parent_node remapping and edge remapping in the same save.
        self.client.put(
            f"/api/v1/agent-workflows/{self.workflow.id}/graph/",
            {
                "nodes": [
                    {"client_id": "grp", "node_type": WorkflowNode.NodeType.GROUP, "config": {"width": 400}},
                    {"client_id": "child", "node_type": WorkflowNode.NodeType.PROMPT, "parent_client_id": "grp"},
                    {"client_id": "sibling", "node_type": WorkflowNode.NodeType.CATALOG_DATA},
                ],
                "edges": [{"source_client_id": "child", "target_client_id": "sibling"}],
            },
            format="json",
        )
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/duplicate/"

    def test_duplicate_creates_new_workflow_with_copied_name(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["name"], "Source workflow (copy)")
        self.assertEqual(WorkflowDefinition.objects.filter(project=self.project).count(), 2)

    def test_duplicate_always_starts_as_draft_even_if_source_is_active(self):
        response = self.client.post(self.url)
        duplicate = WorkflowDefinition.objects.get(pk=response.data["id"])
        self.assertEqual(self.workflow.status, WorkflowDefinition.Status.ACTIVE)
        self.assertEqual(duplicate.status, WorkflowDefinition.Status.DRAFT)
        self.assertEqual(duplicate.description, "Original description")

    def test_duplicate_copies_nodes_edges_and_parent_nesting_independently(self):
        response = self.client.post(self.url)
        duplicate = WorkflowDefinition.objects.get(pk=response.data["id"])

        self.assertEqual(duplicate.nodes.count(), 3)
        self.assertEqual(duplicate.edges.count(), 1)

        dup_group = duplicate.nodes.get(node_type=WorkflowNode.NodeType.GROUP)
        dup_child = duplicate.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        dup_sibling = duplicate.nodes.get(node_type=WorkflowNode.NodeType.CATALOG_DATA)
        self.assertEqual(dup_child.parent_node_id, dup_group.id)
        self.assertEqual(dup_group.config.get("width"), 400)

        dup_edge = duplicate.edges.get()
        self.assertEqual(dup_edge.source_node_id, dup_child.id)
        self.assertEqual(dup_edge.target_node_id, dup_sibling.id)

        # Independent copies, not shared rows — editing the source's node
        # count later must never affect the duplicate.
        self.assertNotEqual(dup_group.id, self.workflow.nodes.get(node_type=WorkflowNode.NodeType.GROUP).id)

    def test_duplicate_name_increments_past_existing_copies(self):
        self.client.post(self.url)
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["name"], "Source workflow (copy 2)")

    def test_viewer_cannot_duplicate(self):
        _, viewer, project = make_project("wfdupviewer", role=UserProjectRole.Role.VIEWER)
        workflow = WorkflowDefinition.objects.create(project=project, name="Viewer workflow")
        self.client.force_authenticate(viewer)
        response = self.client.post(f"/api/v1/agent-workflows/{workflow.id}/duplicate/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(WorkflowDefinition.objects.filter(project=project).count(), 1)


class LegacyStatusApiTests(APITestCase):
    """Status.LEGACY — a superuser-only status
    meaning "platform-wide default agent." Covers the two halves of the
    guardrail: only a superuser may set/clear it (WorkflowDefinitionSerializer
    .validate_status), and a Legacy workflow's graph becomes readable
    (never writable) by someone with no membership at all in its owning org
    (agents_studio.permissions.HasModulePermissionOrLegacyRead)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("legacystatus")
        self.workflow = WorkflowDefinition.objects.create(
            project=self.project, name="Candidate Agent", status=WorkflowDefinition.Status.ACTIVE
        )
        self.url = f"/api/v1/agent-workflows/{self.workflow.id}/"

    def test_non_superuser_cannot_set_status_to_legacy(self):
        self.client.force_authenticate(self.user)
        response = self.client.patch(self.url, {"status": "legacy"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.status, WorkflowDefinition.Status.ACTIVE)

    def test_superuser_can_set_status_to_legacy(self):
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client.force_authenticate(self.user)
        response = self.client.patch(self.url, {"status": "legacy"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.status, WorkflowDefinition.Status.LEGACY)

    def test_non_superuser_cannot_clear_legacy_status(self):
        self.workflow.status = WorkflowDefinition.Status.LEGACY
        self.workflow.save(update_fields=["status"])
        self.client.force_authenticate(self.user)
        response = self.client.patch(self.url, {"status": "draft"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.status, WorkflowDefinition.Status.LEGACY)

    def test_superuser_can_clear_legacy_status(self):
        self.workflow.status = WorkflowDefinition.Status.LEGACY
        self.workflow.save(update_fields=["status"])
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client.force_authenticate(self.user)
        response = self.client.patch(self.url, {"status": "draft"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.status, WorkflowDefinition.Status.DRAFT)

    def test_non_superuser_can_still_set_draft_and_active(self):
        self.client.force_authenticate(self.user)
        response = self.client.patch(self.url, {"status": "archived"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_graph_read_allowed_cross_org_for_legacy_workflow(self):
        self.workflow.status = WorkflowDefinition.Status.LEGACY
        self.workflow.save(update_fields=["status"])
        _, outsider, _ = make_project("legacystatusoutsider")
        self.client.force_authenticate(outsider)
        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/graph/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_graph_write_still_blocked_cross_org_for_legacy_workflow(self):
        self.workflow.status = WorkflowDefinition.Status.LEGACY
        self.workflow.save(update_fields=["status"])
        _, outsider, _ = make_project("legacystatuswriter")
        self.client.force_authenticate(outsider)
        response = self.client.put(f"/api/v1/agent-workflows/{self.workflow.id}/graph/", {"nodes": []}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.data)

    def test_non_legacy_workflow_graph_read_still_blocked_cross_org(self):
        _, outsider, _ = make_project("legacystatusnonleg")
        self.client.force_authenticate(outsider)
        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/graph/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.data)


class WorkflowVersioningApiTests(APITestCase):
    """Versioning: snapshot the current graph, list versions, read
    a version's full snapshot, and restore one (non-destructively)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("versioning")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="V", created_by=self.user)
        self.prompt = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.PROMPT, label="Start"
        )
        self.answer = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Answer",
            config={"prompt_builder": {"steps": []}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt, target_node=self.answer,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        self.versions_url = f"/api/v1/agent-workflows/{self.workflow.id}/versions/"

    def test_snapshot_captures_the_current_graph_and_numbers_from_one(self):
        response = self.client.post(self.versions_url, {"label": "first cut"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["version_number"], 1)
        self.assertEqual(response.data["label"], "first cut")
        self.assertEqual(response.data["node_count"], 2)
        self.assertEqual(response.data["edge_count"], 1)

        r2 = self.client.post(self.versions_url, {}, format="json")
        self.assertEqual(r2.data["version_number"], 2)

    def test_list_returns_versions_newest_first_without_the_snapshot(self):
        self.client.post(self.versions_url, {"label": "a"}, format="json")
        self.client.post(self.versions_url, {"label": "b"}, format="json")
        response = self.client.get(self.versions_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([v["version_number"] for v in response.data], [2, 1])
        self.assertNotIn("snapshot", response.data[0])

    def test_detail_includes_the_full_snapshot(self):
        created = self.client.post(self.versions_url, {}, format="json").data
        response = self.client.get(f"{self.versions_url}{created['id']}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        snapshot = response.data["snapshot"]
        self.assertEqual(len(snapshot["nodes"]), 2)
        self.assertEqual(len(snapshot["edges"]), 1)
        labels = {n["label"] for n in snapshot["nodes"]}
        self.assertEqual(labels, {"Start", "Answer"})

    def test_restore_replaces_the_live_graph_and_is_non_destructive(self):
        # v1 = the two-node graph.
        v1 = self.client.post(self.versions_url, {"label": "two nodes"}, format="json").data

        # Mutate the live graph: drop the Answer node (and its edge).
        self.answer.delete()
        self.assertEqual(self.workflow.nodes.count(), 1)

        # Snapshot the mutated state too, then restore v1.
        self.client.post(self.versions_url, {"label": "one node"}, format="json")
        restore_url = f"{self.versions_url}{v1['id']}/restore/"
        response = self.client.post(restore_url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        # The live graph is back to two nodes + one edge.
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.nodes.count(), 2)
        self.assertEqual(self.workflow.edges.count(), 1)
        self.assertEqual({n.label for n in self.workflow.nodes.all()}, {"Start", "Answer"})

        # Non-destructive: an auto-snapshot of the pre-restore state was taken.
        auto = self.workflow.versions.filter(label__startswith="Auto-saved before restoring").first()
        self.assertIsNotNone(auto)
        self.assertEqual(auto.node_count, 1)

    def test_restore_preserves_parent_nesting(self):
        group = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GROUP, label="Box"
        )
        self.answer.parent_node = group
        self.answer.save(update_fields=["parent_node"])
        v = self.client.post(self.versions_url, {}, format="json").data

        # Flatten: remove the nesting, then restore.
        self.answer.parent_node = None
        self.answer.save(update_fields=["parent_node"])
        self.client.post(f"{self.versions_url}{v['id']}/restore/", {}, format="json")

        restored_answer = self.workflow.nodes.get(label="Answer")
        restored_group = self.workflow.nodes.get(label="Box")
        self.assertEqual(restored_answer.parent_node_id, restored_group.id)

    def test_versions_are_scoped_to_their_workflow(self):
        other = WorkflowDefinition.objects.create(project=self.project, name="Other", created_by=self.user)
        self.client.post(self.versions_url, {}, format="json")
        response = self.client.get(f"/api/v1/agent-workflows/{other.id}/versions/")
        self.assertEqual(response.data, [])


class WorkflowTemplateApiTests(APITestCase):
    """The agent template library: list templates available to a
    project (its own + platform LEGACY templates) and create a fresh draft from
    one via the shared deep-clone."""

    def setUp(self):
        self.org, self.user, self.project = make_project("templates")
        self.client.force_authenticate(self.user)
        # A template owned by this project.
        self.own_template = WorkflowDefinition.objects.create(
            project=self.project, name="Own template", created_by=self.user, is_template=True
        )
        self.prompt = WorkflowNode.objects.create(
            workflow=self.own_template, node_type=WorkflowNode.NodeType.PROMPT, label="Start"
        )
        self.answer = WorkflowNode.objects.create(
            workflow=self.own_template, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Answer"
        )
        WorkflowEdge.objects.create(
            workflow=self.own_template, source_node=self.prompt, target_node=self.answer,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        # A non-template workflow in this project — must not be listed.
        WorkflowDefinition.objects.create(project=self.project, name="Regular", created_by=self.user)
        self.templates_url = f"/api/v1/projects/{self.project.id}/agent-workflow-templates/"

    def _other_project(self):
        _, other_user, other_project = make_project("othertpl")
        return other_project, other_user

    def test_list_returns_own_templates_only_by_default(self):
        response = self.client.get(self.templates_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = {t["name"] for t in response.data}
        self.assertEqual(names, {"Own template"})

    def test_platform_legacy_template_is_visible_from_another_project(self):
        other_project, other_user = self._other_project()
        # A platform template: is_template + LEGACY (LEGACY set directly here,
        # bypassing the superuser-gated serializer — that gate is tested
        # elsewhere; this proves the *visibility* rule).
        WorkflowDefinition.objects.create(
            project=self.project, name="Platform tpl", created_by=self.user,
            is_template=True, status=WorkflowDefinition.Status.LEGACY,
        )
        self.client.force_authenticate(other_user)
        response = self.client.get(f"/api/v1/projects/{other_project.id}/agent-workflow-templates/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = {t["name"] for t in response.data}
        # Own project's non-platform template is NOT visible; the platform one is.
        self.assertEqual(names, {"Platform tpl"})

    def test_create_from_template_deep_clones_as_a_draft_in_this_project(self):
        url = f"{self.templates_url}{self.own_template.id}/create/"
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        clone = WorkflowDefinition.objects.get(id=response.data["id"])
        self.assertEqual(clone.project_id, self.project.id)
        self.assertEqual(clone.status, WorkflowDefinition.Status.DRAFT)
        self.assertFalse(clone.is_template)
        self.assertEqual(clone.nodes.count(), 2)
        self.assertEqual(clone.edges.count(), 1)
        self.assertNotEqual(clone.id, self.own_template.id)

    def test_cannot_create_from_a_foreign_non_platform_template(self):
        other_project, _ = self._other_project()
        # Try to clone this project's own (non-platform) template into the other
        # project — it isn't available there, so 404.
        response = self.client.post(
            f"/api/v1/projects/{other_project.id}/agent-workflow-templates/{self.own_template.id}/create/",
            {}, format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_is_template_flag_round_trips_through_the_update_endpoint(self):
        regular = WorkflowDefinition.objects.create(project=self.project, name="Flag me", created_by=self.user)
        response = self.client.patch(
            f"/api/v1/agent-workflows/{regular.id}/", {"is_template": True}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        regular.refresh_from_db()
        self.assertTrue(regular.is_template)


class WorkflowSecretApiTests(APITestCase):
    """Secret store — project-scoped, encrypted-at-rest, write-only:
    a value goes in but is never returned; only its name comes back."""

    def setUp(self):
        self.org, self.user, self.project = make_project("secrets")
        self.client.force_authenticate(self.user)
        self.url = f"/api/v1/projects/{self.project.id}/agent-secrets/"

    def test_create_returns_the_name_but_never_the_value(self):
        response = self.client.post(self.url, {"name": "API_TOKEN", "value": "s3cr3t"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["name"], "API_TOKEN")
        self.assertTrue(response.data["has_value"])
        self.assertNotIn("value", response.data)

    def test_value_is_stored_encrypted_not_in_plaintext(self):
        from django.db import connection

        self.client.post(self.url, {"name": "TOK", "value": "plaintextsecret"}, format="json")
        from .models import WorkflowSecret

        secret = WorkflowSecret.objects.get(project=self.project, name="TOK")
        # Model access decrypts transparently...
        self.assertEqual(secret.value_encrypted, "plaintextsecret")
        # ...but the raw DB column does not contain the plaintext.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT value_encrypted FROM agents_studio_workflowsecret WHERE id = %s", [secret.id]
            )
            raw = cursor.fetchone()[0]
        self.assertNotIn("plaintextsecret", raw)

    def test_list_never_includes_values(self):
        self.client.post(self.url, {"name": "A", "value": "1"}, format="json")
        self.client.post(self.url, {"name": "B", "value": "2"}, format="json")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({s["name"] for s in response.data}, {"A", "B"})
        for s in response.data:
            self.assertNotIn("value", s)
            self.assertTrue(s["has_value"])

    def test_duplicate_name_is_rejected(self):
        self.client.post(self.url, {"name": "DUP", "value": "1"}, format="json")
        response = self.client.post(self.url, {"name": "DUP", "value": "2"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_name_charset_is_rejected(self):
        response = self.client.post(self.url, {"name": "bad name!", "value": "1"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_value_can_be_updated_via_patch(self):
        created = self.client.post(self.url, {"name": "ROT", "value": "old"}, format="json").data
        r = self.client.patch(f"{self.url}{created['id']}/", {"value": "new"}, format="json")
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        from .models import WorkflowSecret

        self.assertEqual(WorkflowSecret.objects.get(id=created["id"]).value_encrypted, "new")

    def test_secrets_are_scoped_to_their_project(self):
        self.client.post(self.url, {"name": "MINE", "value": "1"}, format="json")
        _, other_user, other_project = make_project("othersecrets")
        self.client.force_authenticate(other_user)
        response = self.client.get(f"/api/v1/projects/{other_project.id}/agent-secrets/")
        self.assertEqual(response.data, [])

    def test_delete_removes_a_secret(self):
        created = self.client.post(self.url, {"name": "GONE", "value": "1"}, format="json").data
        r = self.client.delete(f"{self.url}{created['id']}/")
        self.assertEqual(r.status_code, status.HTTP_204_NO_CONTENT)
        from .models import WorkflowSecret

        self.assertFalse(WorkflowSecret.objects.filter(id=created["id"]).exists())


class PlanAgentApiTests(APITestCase):
    """Autonomous agents N1 — the plan-agent endpoint: PERCEIVE + PLAN + render
    into a proposed draft WorkflowDefinition."""

    def setUp(self):
        from apps.agents_workspace.tests import make_datasource

        self.org, self.user, self.project = make_project("planagent")
        self.client.force_authenticate(self.user)
        self.datasource = make_datasource(self.project, self.user)
        self.url = f"/api/v1/projects/{self.project.id}/plan-agent/"

    def _plan_payload(self):
        return {
            "steps": [
                {"intent": "Load catalog", "tool": "catalog_data", "args": {"groups": ["tables"]},
                 "expected_output_kind": "catalog_data", "why": "context"},
                {"intent": "Answer", "tool": "get_answer", "args": {"prompt": "Summarize"},
                 "expected_output_kind": "get_answer", "why": "produce"},
            ],
            "unknowns": [], "confidence": 0.7,
        }

    @patch("apps.agents_runtime.perception.relevant_catalog_context", return_value="sales.orders(id:int)")
    @patch("apps.agents_runtime.planner.generate_structured")
    def test_plans_and_creates_a_proposed_draft_workflow(self, mock_generate, mock_perceive):
        mock_generate.return_value = self._plan_payload()
        response = self.client.post(
            self.url, {"objective": "Summarize revenue", "datasource_id": self.datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertTrue(response.data["is_agent_generated"])
        self.assertEqual(response.data["status"], "draft")
        self.assertEqual(response.data["generated_from_objective"], "Summarize revenue")
        workflow = WorkflowDefinition.objects.get(id=response.data["id"])
        self.assertEqual(workflow.nodes.count(), 3)  # trigger + 2 steps

    def test_requires_an_objective_and_a_project_datasource(self):
        r1 = self.client.post(self.url, {"objective": "", "datasource_id": self.datasource.id}, format="json")
        self.assertEqual(r1.status_code, status.HTTP_400_BAD_REQUEST)
        r2 = self.client.post(self.url, {"objective": "do it", "datasource_id": 999999}, format="json")
        self.assertEqual(r2.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("apps.agents_runtime.perception.relevant_catalog_context", return_value="")
    @patch("apps.agents_runtime.planner.generate_structured")
    def test_an_invalid_plan_is_a_400_not_a_500(self, mock_generate, mock_perceive):
        mock_generate.return_value = {"steps": [{"tool": "http_tool", "args": {}, "expected_output_kind": "http_tool"}]}
        # http_tool is a WRITE tool, excluded from the default read-only grant.
        response = self.client.post(
            self.url, {"objective": "call an api", "datasource_id": self.datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "plan_error")

    @patch("apps.agents_runtime.perception.relevant_catalog_context", return_value="")
    @patch("apps.agents_runtime.planner.generate_structured")
    def test_llm_failure_is_a_502(self, mock_generate, mock_perceive):
        from apps.llm.client import LLMError

        mock_generate.side_effect = LLMError("no provider configured")
        response = self.client.post(
            self.url, {"objective": "do it", "datasource_id": self.datasource.id}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(response.data["code"], "llm_error")


class AgentSpendAndCancelApiTests(APITestCase):
    """Ops-console first slice — per-agent LLM spend in the Runs view, and a kill
    switch that cancels a paused run."""

    def setUp(self):
        from apps.agents_workspace.tests import make_datasource

        self.org, self.user, self.project = make_project("ops")
        self.client.force_authenticate(self.user)
        self.workflow = WorkflowDefinition.objects.create(project=self.project, name="Ops", created_by=self.user)
        self.datasource = make_datasource(self.project, self.user)

    def _run(self, status_value):
        from apps.agents_runtime.models import WorkflowRun
        from apps.agents_workspace.models import AgentChatSession

        session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        return WorkflowRun.objects.create(workflow=self.workflow, session=session, status=status_value)

    def test_runs_view_reports_this_agents_llm_spend(self):
        from apps.llm.models import LLMCallLog, LLMProviderConfig

        LLMCallLog.objects.create(
            project=self.project, task_name="agents_workspace_get_answer",
            provider=LLMProviderConfig.Provider.CLAUDE, scope_type=LLMCallLog.ScopeType.GET_ANSWER,
            scope_id=self.workflow.id, prompt="p", status=LLMCallLog.Status.SUCCESS,
            prompt_tokens=1000, completion_tokens=500,
        )
        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/runs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        spend = response.data["spend"]
        self.assertEqual(spend["llm_calls"], 1)
        self.assertEqual(spend["total_tokens"], 1500)
        # 1000/1e6*3 + 500/1e6*15 = 0.003 + 0.0075 = 0.0105
        self.assertAlmostEqual(spend["estimated_cost_usd"], 0.0105, places=4)

    def test_spend_excludes_other_agents_logs(self):
        from apps.llm.models import LLMCallLog, LLMProviderConfig

        other = WorkflowDefinition.objects.create(project=self.project, name="Other", created_by=self.user)
        LLMCallLog.objects.create(
            project=self.project, task_name="x", provider=LLMProviderConfig.Provider.CLAUDE,
            scope_type=LLMCallLog.ScopeType.GET_ANSWER, scope_id=other.id, prompt="p",
            status=LLMCallLog.Status.SUCCESS, prompt_tokens=999, completion_tokens=999,
        )
        response = self.client.get(f"/api/v1/agent-workflows/{self.workflow.id}/runs/")
        self.assertEqual(response.data["spend"]["llm_calls"], 0)

    def test_cancel_a_paused_run(self):
        from apps.agents_runtime.models import WorkflowRun

        run = self._run(WorkflowRun.Status.PAUSED)
        response = self.client.post(f"/api/v1/agent-workflows/{self.workflow.id}/runs/{run.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.CANCELLED)
        self.assertIsNotNone(run.finished_at)

    def test_cannot_cancel_a_running_run(self):
        from apps.agents_runtime.models import WorkflowRun

        run = self._run(WorkflowRun.Status.RUNNING)
        response = self.client.post(f"/api/v1/agent-workflows/{self.workflow.id}/runs/{run.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.RUNNING)

    def test_cancel_finalizes_a_pending_chat_message(self):
        from apps.agents_runtime.models import WorkflowRun
        from apps.agents_workspace.models import AgentChatMessage, AgentChatSession

        session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        message = AgentChatMessage.objects.create(
            session=session, role=AgentChatMessage.Role.ASSISTANT, content="",
            status=AgentChatMessage.Status.PENDING_USER_INPUT, pending_interrupt={"question": "which?"},
        )
        run = WorkflowRun.objects.create(
            workflow=self.workflow, session=session, message=message, status=WorkflowRun.Status.PAUSED
        )
        self.client.post(f"/api/v1/agent-workflows/{self.workflow.id}/runs/{run.id}/cancel/")
        message.refresh_from_db()
        self.assertEqual(message.status, AgentChatMessage.Status.FINAL)
        self.assertIsNone(message.pending_interrupt)


class AgentCharterApiTests(APITestCase):
    """Autonomous agents N2 Phase A — the AgentCharter contract: project-scoped
    CRUD, deny-by-default tools, the DRAFT_ONLY write ceiling, and immutable
    versioning."""

    def setUp(self):
        self.org, self.user, self.project = make_project("charter")
        self.client.force_authenticate(self.user)
        self.url = f"/api/v1/projects/{self.project.id}/agent-charters/"

    def _payload(self, **overrides):
        payload = {
            "name": "Revenue explorer",
            "objective": "Explore revenue trends",
            "granted_tools": ["catalog_data", "get_answer"],
            "max_tokens": 100000,
            "max_cost_usd": 2.0,
        }
        payload.update(overrides)
        return payload

    def test_create_snapshots_version_one(self):
        response = self.client.post(self.url, self._payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["write_authority"], "draft_only")  # default
        from .models import AgentCharter

        charter = AgentCharter.objects.get(id=response.data["id"])
        self.assertEqual(charter.versions.count(), 1)
        self.assertEqual(charter.versions.first().version_number, 1)
        self.assertEqual(charter.versions.first().snapshot["objective"], "Explore revenue trends")

    def test_editing_snapshots_a_new_version(self):
        created = self.client.post(self.url, self._payload(), format="json").data
        r = self.client.patch(f"{self.url}{created['id']}/", {"objective": "Explore margins"}, format="json")
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        from .models import AgentCharter

        charter = AgentCharter.objects.get(id=created["id"])
        self.assertEqual(charter.versions.count(), 2)
        # The versions endpoint lists newest-first with the frozen snapshots.
        vresp = self.client.get(f"{self.url}{created['id']}/versions/")
        self.assertEqual([v["version_number"] for v in vresp.data], [2, 1])
        self.assertEqual(vresp.data[0]["snapshot"]["objective"], "Explore margins")
        self.assertEqual(vresp.data[1]["snapshot"]["objective"], "Explore revenue trends")

    def test_unknown_tool_is_rejected(self):
        response = self.client.post(self.url, self._payload(granted_tools=["catalog_data", "not_a_tool"]), format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_write_authority_cannot_exceed_draft_only(self):
        # WRITE_WITH_APPROVAL isn't a valid choice — the ceiling is structural.
        response = self.client.post(self.url, self._payload(write_authority="write_with_approval"), format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_none_and_draft_only_are_accepted(self):
        r1 = self.client.post(self.url, self._payload(name="A", write_authority="none"), format="json")
        r2 = self.client.post(self.url, self._payload(name="B", write_authority="draft_only"), format="json")
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)

    def test_data_scope_datasource_must_be_in_project(self):
        response = self.client.post(self.url, self._payload(data_scope={"datasource_ids": [999999]}), format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_name_is_rejected(self):
        self.client.post(self.url, self._payload(name="Dup"), format="json")
        response = self.client.post(self.url, self._payload(name="Dup"), format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_charters_are_scoped_to_their_project(self):
        self.client.post(self.url, self._payload(), format="json")
        _, other_user, other_project = make_project("othercharter")
        self.client.force_authenticate(other_user)
        response = self.client.get(f"/api/v1/projects/{other_project.id}/agent-charters/")
        self.assertEqual(response.data, [])


class AgentToolsApiTests(APITestCase):
    """N2 Phase A — the tool menu endpoint that drives the charter UI's tool
    checkboxes (so the frontend never duplicates the registry)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("agenttools")
        self.client.force_authenticate(self.user)

    def test_lists_the_tool_registry(self):
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-tools/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        slugs = {t["slug"] for t in response.data}
        self.assertIn("get_answer", slugs)
        self.assertIn("http_tool", slugs)
        # Each entry carries what the UI needs (title, authority).
        get_answer = next(t for t in response.data if t["slug"] == "get_answer")
        self.assertIn("title", get_answer)
        self.assertIn(get_answer["authority"], ("read", "write"))


class AgentCharterRunApiTests(APITestCase):
    """N2 Phase B — launching an autonomous run from a charter and listing its
    runs (the reasoning loop itself is tested in agents_runtime.test_reasoning)."""

    def setUp(self):
        self.org, self.user, self.project = make_project("charterrun")
        self.client.force_authenticate(self.user)
        from .models import AgentCharter, AgentCharterVersion

        self.charter = AgentCharter.objects.create(
            project=self.project, name="Runner", objective="do it", granted_tools=["get_answer"], created_by=self.user
        )
        AgentCharterVersion.objects.create(charter=self.charter, version_number=1, snapshot=self.charter.snapshot())
        self.url = f"/api/v1/projects/{self.project.id}/agent-charters/{self.charter.id}/run/"

    @patch("apps.agents_runtime.tasks.drive_autonomous_run_task.delay")
    def test_run_creates_an_autonomous_run_and_dispatches(self, mock_delay):
        from apps.agents_runtime.models import WorkflowRun

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        run = WorkflowRun.objects.get(id=response.data["run_id"])
        self.assertEqual(run.kind, WorkflowRun.Kind.AUTONOMOUS)
        self.assertEqual(run.charter_version.charter_id, self.charter.id)
        mock_delay.assert_called_once_with(run.id, self.user.id)

    @patch("apps.agents_runtime.tasks.drive_autonomous_run_task.delay")
    def test_runs_lists_this_charters_runs(self, mock_delay):
        self.client.post(self.url, {}, format="json")
        response = self.client.get(f"/api/v1/projects/{self.project.id}/agent-charters/{self.charter.id}/runs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["runs"]), 1)
        self.assertIn("status", response.data["runs"][0])
        self.assertIn("pass_rate", response.data)
