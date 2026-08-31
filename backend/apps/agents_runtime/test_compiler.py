from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode
from apps.agents_workspace.models import (
    AgentChatMessage,
    AgentChatMessageExecuteQuery,
    AgentChatMessageGetAnswer,
    AgentChatSession,
)
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project
from apps.catalog.models import DsColumn, DsTable

from .compiler import (
    CallAgentError,
    IfConditionNotEvaluable,
    NodeExecutorNotRegistered,
    RepeatUntilExceededCap,
    UnsupportedEdgeType,
    UnsupportedLoopBody,
    WorkflowCompiler,
    _prompt_node,
    _retry_policy_for,
    evaluate_success_condition_operator,
    resume_workflow,
    run_workflow,
)
from .inputs_outputs import NotYetSupported
from .models import WorkflowNodeRun, WorkflowRun
from .state import GetAnswerOutput


# TransactionTestCase, not TestCase — the LangGraph checkpointer uses its own
# real psycopg3 connection, independent of Django's ORM connection. Plain
# TestCase wraps each test in an outer transaction never actually committed;
# a genuinely separate connection needs the real thing, same reasoning
# ForEachConcurrencyExecutionApiTests already established for this codebase's
# own prior real-concurrency test (Dix-huitième étape).
class RunWorkflowTests(TransactionTestCase):
    # Restores migration-seeded reference data (DBType) that
    # TransactionTestCase's real per-test table truncation would otherwise
    # wipe after this class's first test — same fix already established for
    # this codebase's own ForEachConcurrencyExecutionApiTests.
    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("compiler")
        self.workflow = make_agent_workflow(self.project, name="Compiler test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )

    def test_prompt_only_graph_compiles_invokes_checkpoints_and_tracks(self):
        # The smallest possible graph: real compile + invoke + Postgres
        # checkpoint + WorkflowRun/WorkflowNodeRun rows.
        run, final_state = run_workflow(self.workflow, self.session, message_id=1)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIsNotNone(run.finished_at)
        self.assertTrue(run.langgraph_thread_id)

        node_runs = list(run.node_runs.all())
        self.assertEqual(len(node_runs), 1)
        self.assertEqual(node_runs[0].node_type, WorkflowNode.NodeType.PROMPT)
        self.assertEqual(node_runs[0].status, WorkflowNodeRun.Status.COMPLETED)

        prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        output = final_state["node_outputs"][prompt_node.label or "Prompt"]
        self.assertEqual(output["kind"], "prompt")
        self.assertEqual(output["message_id"], 1)

    def test_a_second_run_gets_its_own_thread_id_and_reruns_cleanly(self):
        # Proves runs are genuinely independent — same workflow, two runs,
        # no cross-contamination of checkpoint state.
        first, _ = run_workflow(self.workflow, self.session, message_id=1)
        second, _ = run_workflow(self.workflow, self.session, message_id=2)
        self.assertNotEqual(first.langgraph_thread_id, second.langgraph_thread_id)
        self.assertEqual(second.status, WorkflowRun.Status.COMPLETED)

    def test_missing_prompt_node_fails_loudly_at_compile(self):
        empty_workflow = make_agent_workflow(self.project, name="No prompt", trigger_type=None)
        empty_workflow.nodes.all().delete()
        run = WorkflowRun.objects.create(workflow=empty_workflow, session=self.session)
        with self.assertRaises(ValueError):
            WorkflowCompiler(empty_workflow).build(run)

    def test_prompt_plus_real_inputs_outputs_nodes_via_the_default_registry(self):
        # Integration check: the *real* NODE_EXECUTORS registry
        # (no node_executors override) has document/custom_input
        # registered alongside prompt — proving the registry wiring itself,
        # not just each node function in isolation (test_inputs_outputs.py).
        prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        doc_node = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.DOCUMENT, label="Doc")
        var_node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Var", config={"input_type": "manual_entry"}
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=prompt_node, target_node=doc_node, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=doc_node, target_node=var_node, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="real message text")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        # The Prompt node's own real `label` is blank (make_agent_workflow's
        # default) — its node_outputs key falls back to "Prompt"
        # (_prompt_node's own fallback), but WorkflowNodeRun.node_label
        # still stores the raw (blank) label, not the fallback.
        self.assertIn("Prompt", final_state["node_outputs"])
        self.assertEqual(final_state["node_outputs"]["Doc"]["attachments"], [])
        self.assertEqual(final_state["node_outputs"]["Var"]["text"], "real message text")

    def test_filter_node_with_no_source_compiles_and_runs_to_an_empty_result(self):
        # filter_relevant_items/chunk_input have real executors
        # (transforms.py). With no source configured a Filter degrades to an
        # empty typed result — the graph still compiles and runs to completion,
        # never a failure. (project_intervention's interrupt() is covered in
        # ProjectInterventionTests.)
        prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        transform = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS, label="Review"
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=prompt_node, target_node=transform, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="hi")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(final_state["node_outputs"]["Review"]["kind"], "filter_relevant_items")
        self.assertEqual(final_state["node_outputs"]["Review"]["items"], [])
        transform_run = run.node_runs.get(node_label="Review")
        self.assertEqual(transform_run.status, WorkflowNodeRun.Status.COMPLETED)


class WorkflowCompilerNodeRegistryTests(TransactionTestCase):
    """Proves the compiler's generic node/edge mechanics using synthetic
    test-only executors (`GetAnswerOutput`-shaped, but hand-written, not the
    real `get_answer_node` — that's `test_actions.py`'s own job) — keeps
    this class's proof of the compiler's own contract independent of
    whichever ACTION node functions happen to be registered."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("compilerreg")
        self.workflow = make_agent_workflow(self.project, name="Registry test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def test_unregistered_node_type_raises_at_compile_not_at_run(self):
        # Every real node type has a registered executor, so this uses an
        # explicit synthetic registry missing a real, DB-valid type — proving
        # the compiler's own contract generically rather than depending on
        # which real types happen to be unregistered.
        WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Var")
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(NodeExecutorNotRegistered):
            WorkflowCompiler(self.workflow, node_executors={WorkflowNode.NodeType.PROMPT: _prompt_node}).build(run)

    def test_default_edge_chains_two_synthetic_nodes(self):
        second = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Second")
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=second, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )

        def fake_second(state, node):
            return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="")}}

        executors = {WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.CUSTOM_INPUT: fake_second}
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        graph = WorkflowCompiler(self.workflow, node_executors=executors).build(run).compile()
        final_state = graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": []})

        self.assertIn("Second", final_state["node_outputs"])
        # Both nodes' contributions must coexist — regression guard: if
        # merge_node_outputs isn't wired in as AgentRunState's actual
        # reducer, only the *last* node's write survives.
        self.assertIn("Prompt", final_state["node_outputs"])
        node_runs = {nr.node_label: nr.status for nr in run.node_runs.all()}
        self.assertEqual(node_runs["Second"], WorkflowNodeRun.Status.COMPLETED)

    def test_assistant_message_is_narrated_before_the_node_executor_runs(self):
        # _tracked's own narration call must land before
        # the node's real work starts — proven by
        # having the fake executor itself read the live DB value.
        second = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Second")
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=second, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        assistant_message = AgentChatMessage.objects.create(session=self.session, role="assistant", content="")
        seen_steps = []

        def fake_second(state, node):
            assistant_message.refresh_from_db()
            seen_steps.append(assistant_message.current_step)
            return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="")}}

        executors = {WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.CUSTOM_INPUT: fake_second}
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        graph = WorkflowCompiler(self.workflow, node_executors=executors, assistant_message=assistant_message).build(run).compile()
        graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": []})

        self.assertEqual(seen_steps, ['Running "Second"…'])
        assistant_message.refresh_from_db()
        self.assertEqual(assistant_message.current_step, 'Running "Second"…')

    def test_on_success_and_on_failure_route_to_the_real_matching_branch(self):
        # The highest-risk contract this step exists to prove: routing reads
        # the source node's own real TypedNodeOutput.error, not a separate
        # status channel — success and failure both tested against the
        # *same* graph shape, only the fake executor's own output differs.
        success_target = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="OnSuccess")
        failure_target = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="OnFailure")
        action = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Action")
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=action, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=action, target_node=success_target, edge_type=WorkflowEdge.EdgeType.ON_SUCCESS)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=action, target_node=failure_target, edge_type=WorkflowEdge.EdgeType.ON_FAILURE)

        def make_action_executor(should_fail):
            def action_executor(state, node):
                return {
                    "node_outputs": {
                        node.label: GetAnswerOutput(kind="get_answer", answer={}, error="boom" if should_fail else "")
                    }
                }
            return action_executor

        def branch_executor(state, node):
            return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="")}}

        for should_fail, expected_branch, other_branch in [(False, "OnSuccess", "OnFailure"), (True, "OnFailure", "OnSuccess")]:
            executors = {
                WorkflowNode.NodeType.PROMPT: _prompt_node,
                WorkflowNode.NodeType.GET_ANSWER: make_action_executor(should_fail),
                WorkflowNode.NodeType.CUSTOM_INPUT: branch_executor,
            }
            run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
            graph = WorkflowCompiler(self.workflow, node_executors=executors).build(run).compile()
            final_state = graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": []})
            self.assertIn(expected_branch, final_state["node_outputs"], f"should_fail={should_fail}")
            self.assertNotIn(other_branch, final_state["node_outputs"], f"should_fail={should_fail}")
            # Every earlier node's own contribution must also still be
            # present — see test_default_edge_chains_two_synthetic_nodes'
            # identical note on the real reducer-wiring bug this catches.
            self.assertIn("Prompt", final_state["node_outputs"], f"should_fail={should_fail}")
            self.assertIn("Action", final_state["node_outputs"], f"should_fail={should_fail}")

    def test_condition_true_edge_raises_unsupported_at_compile(self):
        target = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="T")
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=target, edge_type=WorkflowEdge.EdgeType.CONDITION_TRUE
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow, node_executors={WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.CUSTOM_INPUT: lambda s, n: {}}).build(run)

    def test_loop_body_edge_raises_unsupported_at_compile(self):
        target = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="T")
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=target, edge_type=WorkflowEdge.EdgeType.LOOP_BODY
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow, node_executors={WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.CUSTOM_INPUT: lambda s, n: {}}).build(run)

    def test_group_nodes_are_excluded_from_compilation(self):
        # Purely visual — never a LangGraph node, never a container with an
        # effect (§3.2). A GROUP-typed node with no registered executor must
        # NOT raise NodeExecutorNotRegistered, proving it's actually skipped.
        WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.GROUP, label="Visual group")
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        graph = WorkflowCompiler(self.workflow).build(run)  # must not raise
        self.assertIsNotNone(graph)

    def test_failing_node_run_is_recorded_as_failed_with_error_message(self):
        def boom(state, node):
            raise RuntimeError("synthetic failure")

        second = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Boom")
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=second, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        executors = {WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.CUSTOM_INPUT: boom}
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        graph = WorkflowCompiler(self.workflow, node_executors=executors).build(run).compile()

        with self.assertRaises(RuntimeError):
            graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": []})

        boom_run = run.node_runs.get(node_label="Boom")
        self.assertEqual(boom_run.status, WorkflowNodeRun.Status.FAILED)
        self.assertIn("synthetic failure", boom_run.error_message)


class ForEachDispatchTests(TransactionTestCase):
    """Real `for_each` fan-out via LangGraph's own `Send` API,
    proven against the *real* default registry (`get_answer`/
    `execute_query`), not synthetic executors — a real multi-item fan-out
    landing in a `loop_index`-keyed shape."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("foreach")
        self.workflow = make_agent_workflow(self.project, name="ForEach test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _wire_source_and_for_each(self, items_key="queries"):
        source = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Source",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "List queries."}]}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=source, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        for_each = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.FOR_EACH,
            label="Loop",
            config={"loop_items": {"key": items_key}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=source, target_node=for_each, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        return source, for_each

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_nested_get_answer_runs_once_per_real_item_and_resolves_its_own_attribute(self, mock_generate):
        # A ForEach's own iterations run concurrently (Dix-huitième étape) —
        # the two nested Sends can reach the mocked LLM in either order, so
        # the response must depend on what was actually asked, not on call
        # order, for this test to be non-flaky.
        def fake_generate(**kwargs):
            prompt = kwargs["prompt"]
            if "revenue" in prompt:
                return {"answer": "a"}
            if "profit" in prompt:
                return {"answer": "b"}
            return {"queries": [{"q": "revenue"}, {"q": "profit"}]}

        mock_generate.side_effect = fake_generate
        _, for_each = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Per-Item",
            parent_node=for_each,
            config={
                "prompt_builder": {
                    "steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"}]
                }
            },
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        nested_prompts = [c.kwargs["prompt"] for c in mock_generate.call_args_list if "queries" not in c.kwargs["prompt"].lower()]
        self.assertEqual(len(nested_prompts), 2)
        self.assertTrue(any("revenue" in p and "profit" not in p for p in nested_prompts))
        self.assertTrue(any("profit" in p and "revenue" not in p for p in nested_prompts))

        acc = final_state["node_outputs"]["Per-Item"]
        self.assertEqual(acc["kind"], "loop_accumulator")
        self.assertEqual(acc["by_index"][0]["answer"], {"answer": "a"})
        self.assertEqual(acc["by_index"][1]["answer"], {"answer": "b"})

        loop_indexes = {nr.loop_index for nr in run.node_runs.filter(node_label="Per-Item")}
        self.assertEqual(loop_indexes, {0, 1})

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_catalog_data_filter_narrows_records_via_a_direct_sibling_json_extraction(self, mock_generate):
        # The canonical Filter shape — catalog_data and
        # its filtering json_extraction both nested directly in the same
        # for_each — real end to end, proving json_extraction's own stage
        # (stage 0) really does complete before catalog_data's stage reads
        # its per-iteration value, not just via a hand-built state
        # (test_inputs_outputs.py's own unit-level proof of the same logic).
        table_kept = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="products")
        mock_generate.return_value = {"batches": [{"table_ids": [table_kept.id]}]}
        _, for_each = self._wire_source_and_for_each(items_key="batches")
        json_extraction = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract", parent_node=for_each,
            config={"extract_attribute": {"key": "table_ids"}},
        )
        catalog_data = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CATALOG_DATA, label="Filtered Tables", parent_node=for_each,
            config={"catalog_data_groups": ["tables"], "filter": {"enabled": True, "field": "table_id", "operator": "in"}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=json_extraction, target_node=catalog_data, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        acc = final_state["node_outputs"]["Filtered Tables"]
        self.assertEqual(acc["kind"], "loop_accumulator")
        self.assertTrue(acc["by_index"][0]["filtered"])
        self.assertEqual([t["table_name"] for t in acc["by_index"][0]["data"]["tables"]], ["orders"])

    @patch("apps.agents_runtime.actions.run_read_only_query")
    @patch("apps.agents_runtime.actions.generate_structured")
    def test_nested_execute_query_runs_only_after_every_nested_get_answer_across_all_items(self, mock_generate, mock_run_query):
        # Every nested get_answer must finish (across all items) before any
        # nested execute_query runs — guaranteed by a real graph barrier
        # (_stage_barrier_noop).
        def fake_generate(**kwargs):
            prompt = kwargs["prompt"]
            if "1" in prompt:
                return {"sql": "SELECT 1"}
            if "2" in prompt:
                return {"sql": "SELECT 2"}
            return {"queries": [{"sql": "1"}, {"sql": "2"}]}

        def fake_run_query(datasource, sql):
            return {"columns": [], "rows": [], "row_count": int(sql.rsplit(" ", 1)[-1]), "truncated": False}

        mock_generate.side_effect = fake_generate
        mock_run_query.side_effect = fake_run_query
        _, for_each = self._wire_source_and_for_each()
        per_item = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Per-Item SQL",
            parent_node=for_each,
            config={
                "prompt_builder": {
                    "steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "sql"}]
                },
                "response_value": {"key": "sql"},
            },
        )
        run_sql = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.EXECUTE_QUERY,
            label="Run SQL",
            parent_node=for_each,
            config={"query_content": {"source": "response_value", "nodeLabel": "Per-Item SQL"}},
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        mock_run_query.assert_any_call(self.datasource, "SELECT 1")
        mock_run_query.assert_any_call(self.datasource, "SELECT 2")

        acc = final_state["node_outputs"]["Run SQL"]
        self.assertEqual(acc["kind"], "loop_accumulator")
        self.assertEqual({acc["by_index"][0]["result"]["row_count"], acc["by_index"][1]["result"]["row_count"]}, {1, 2})

        # Regression guard: a looped node must cache one row
        # per iteration, keyed by its real loop_index — not all on a single
        # loop_index=None key, which (a) kept only the last iteration and (b),
        # run concurrently, race-created duplicate rows that then failed a
        # later .get() with MultipleObjectsReturned. Two items => two distinct
        # cache rows each, indices {0, 1}.
        ga_indices = set(
            AgentChatMessageGetAnswer.objects.filter(message=message, node_id=per_item.id).values_list("loop_index", flat=True)
        )
        eq_indices = set(
            AgentChatMessageExecuteQuery.objects.filter(message=message, node_id=run_sql.id).values_list("loop_index", flat=True)
        )
        self.assertEqual(ga_indices, {0, 1})
        self.assertEqual(eq_indices, {0, 1})

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_unresolved_loop_items_runs_zero_iterations_not_a_failure(self, mock_generate):
        mock_generate.return_value = {"not_queries": []}
        _, for_each = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Per-Item",
            parent_node=for_each,
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Should never run."}]}},
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertNotIn("Per-Item", final_state["node_outputs"])
        self.assertEqual(run.node_runs.filter(node_label="Per-Item").count(), 0)
        mock_generate.assert_called_once()  # only Source — the nested node never dispatched

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_incremental_variable_accumulates_every_iterations_real_sibling_value(self, mock_generate):
        # The canonical Incremental Variable shape — a
        # direct sibling get_answer's own per-iteration answer, real end to
        # end.
        def fake_generate(**kwargs):
            prompt = kwargs["prompt"]
            if prompt == "a":
                return {"sql_query": "SELECT a"}
            if prompt == "b":
                return {"sql_query": "SELECT b"}
            return {"queries": [{"q": "a"}, {"q": "b"}]}

        mock_generate.side_effect = fake_generate
        _, for_each = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Per-Item SQL",
            parent_node=for_each,
            config={
                "prompt_builder": {
                    "steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"}]
                }
            },
        )
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CUSTOM_INPUT,
            label="All SQL Queries",
            parent_node=for_each,
            config={
                "input_type": "incremental",
                "increment_value_steps": [{"type": "related_item", "nodeType": "get_answer", "nodeLabel": "Per-Item SQL"}],
            },
        )

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        output = final_state["node_outputs"]["All SQL Queries"]
        self.assertEqual(output["kind"], "custom_input")
        self.assertIn('1. {"sql_query": "SELECT a"}', output["text"])
        self.assertIn('2. {"sql_query": "SELECT b"}', output["text"])

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_for_each_continues_to_a_post_loop_node_reading_accumulated_output(self, mock_generate):
        # The "loop, accumulate, then a final answer using the accumulation"
        # pattern. A top-level Get Answer
        # wired *from* the for_each runs once, after every iteration, reading
        # the loop's accumulated Incremental Variable straight from state.
        def fake_generate(**kwargs):
            prompt = kwargs["prompt"]
            if prompt == "a":
                return {"sql_query": "SELECT a"}
            if prompt == "b":
                return {"sql_query": "SELECT b"}
            if "SELECT a" in prompt and "SELECT b" in prompt:
                return {"final": "combined both"}
            return {"queries": [{"q": "a"}, {"q": "b"}]}

        mock_generate.side_effect = fake_generate
        _, for_each = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Per-Item SQL", parent_node=for_each,
            config={"prompt_builder": {"steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"}]}},
        )
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="All SQL", parent_node=for_each,
            config={"input_type": "incremental", "increment_value_steps": [{"type": "related_item", "nodeType": "get_answer", "nodeLabel": "Per-Item SQL"}]},
        )
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [{"type": "workflow_input", "nodeType": "custom_input", "nodeLabel": "All SQL"}]}, "response_value": {"key": "final"}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=for_each, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)

        # The final node ran, after the loop, with the accumulated text in its prompt.
        final_prompt = mock_generate.call_args_list[-1].kwargs["prompt"]
        self.assertIn("SELECT a", final_prompt)
        self.assertIn("SELECT b", final_prompt)
        self.assertEqual(final_state["node_outputs"]["Final"]["response_value"], "combined both")

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_for_each_with_an_empty_loop_still_runs_the_post_loop_continuation(self, mock_generate):
        # Master-data-enough style: the source resolves to zero items, so the
        # loop runs nothing — but the post-loop final answer must still run.
        def fake_generate(**kwargs):
            if "queries" in kwargs["prompt"].lower():
                return {"queries": []}
            return {"final": "used master data only"}

        mock_generate.side_effect = fake_generate
        _, for_each = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Per-Item", parent_node=for_each,
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "never runs"}]}},
        )
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Give the final answer."}]}, "response_value": {"key": "final"}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=for_each, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="List queries.")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertNotIn("Per-Item", final_state["node_outputs"])  # loop ran nothing
        self.assertEqual(final_state["node_outputs"]["Final"]["response_value"], "used master data only")  # but the final answer did

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_incremental_variable_not_directly_nested_in_a_for_each_raises_not_yet_supported(self, mock_generate):
        mock_generate.return_value = {"queries": [{"q": "a"}]}
        _, for_each = self._wire_source_and_for_each()
        group = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GROUP, label="Wrapper", parent_node=for_each
        )
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CUSTOM_INPUT,
            label="Acc",
            parent_node=group,
            config={"input_type": "incremental", "increment_value_steps": []},
        )
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(NotYetSupported):
            run_workflow(self.workflow, self.session, message_id=message.id)

    def test_nested_for_each_raises_unsupported_loop_body_at_compile(self):
        _, outer = self._wire_source_and_for_each()
        WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.FOR_EACH,
            label="Inner",
            parent_node=outer,
            config={"loop_items": {"key": "items"}},
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedLoopBody):
            WorkflowCompiler(self.workflow).build(run)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_a_static_edge_from_a_top_level_node_into_a_loop_body_node_is_ignored(self, mock_generate):
        # A data-flow edge pointing a top-level node straight at a
        # for_each body node must not statically invoke that body node (an
        # empty loop_stack -> IndexError). The edge is ignored; the body
        # node still runs via its loop.
        def fake_generate(**kwargs):
            return {"answer": "x"} if "queries" not in kwargs["prompt"].lower() else {"queries": [{"q": "a"}]}

        mock_generate.side_effect = fake_generate
        source, for_each = self._wire_source_and_for_each()
        nested = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Per-Item", parent_node=for_each,
            config={"prompt_builder": {"steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"}]}},
        )
        # The offending edge: a top-level node -> a loop body node.
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=source, target_node=nested, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)  # must not raise IndexError
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        # The nested node ran via the loop (one iteration), not statically.
        self.assertEqual(final_state["node_outputs"]["Per-Item"]["kind"], "loop_accumulator")

    def test_for_each_with_a_non_default_outgoing_edge_raises_unsupported_edge_type(self):
        # A `default` outgoing edge is now valid (post-loop continuation) —
        # this test's premise changed once that shipped, same pattern as the
        # other "the feature is real now" updates in this suite. A *non*-default
        # outgoing edge (on_success/condition) still has no meaning for a
        # for_each and is still rejected.
        source, for_each = self._wire_source_and_for_each()
        sink = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Sink",
            config={"prompt_builder": {"steps": []}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=for_each, target_node=sink, edge_type=WorkflowEdge.EdgeType.ON_SUCCESS
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)


class EvaluateSuccessConditionOperatorTests(SimpleTestCase):
    """Field-for-field mirror of `evaluateSuccessConditionOperator`
    (`workflow-execution-view.tsx`) — same posture as `catalog_filter.py`'s
    own mirror of `catalogFilter.ts`. A pure function, no DB needed at all
    — `SimpleTestCase`, matching `test_state.py`'s own pure-reducer test
    classes (a bare `TransactionTestCase` here, without
    `serialized_rollback`, was a real first-attempt mistake: mixing it with
    this file's other `serialized_rollback=True` classes corrupted shared
    DB state — `IntegrityError` on `django_content_type`, caught immediately
    by the very next full run)."""

    def test_equals(self):
        self.assertTrue(evaluate_success_condition_operator("equals", "true", "true"))
        self.assertFalse(evaluate_success_condition_operator("equals", "true", "false"))

    def test_contains(self):
        self.assertTrue(evaluate_success_condition_operator("contains", "hello world", "world"))
        self.assertFalse(evaluate_success_condition_operator("contains", "hello world", "bye"))

    def test_starts_with_and_ends_with(self):
        self.assertTrue(evaluate_success_condition_operator("starts_with", "hello world", "hello"))
        self.assertTrue(evaluate_success_condition_operator("ends_with", "hello world", "world"))
        self.assertFalse(evaluate_success_condition_operator("starts_with", "hello world", "world"))

    def test_numeric_operators_coerce_both_sides(self):
        self.assertTrue(evaluate_success_condition_operator("gte", 5, "5"))
        self.assertTrue(evaluate_success_condition_operator("gte", "6", "5"))
        self.assertFalse(evaluate_success_condition_operator("gte", "4", "5"))
        self.assertTrue(evaluate_success_condition_operator("lte", "5", "5"))
        self.assertTrue(evaluate_success_condition_operator("lt", "4", "5"))
        self.assertTrue(evaluate_success_condition_operator("gt", "6", "5"))

    def test_non_numeric_input_to_a_numeric_operator_is_simply_not_met(self):
        # Mirrors the TS Number.isNaN guard — never raises, just false.
        self.assertFalse(evaluate_success_condition_operator("gte", "not-a-number", "5"))
        self.assertFalse(evaluate_success_condition_operator("gt", "5", "not-a-number"))


class IfConditionRoutingTests(TransactionTestCase):
    """Real `condition_true`/`condition_false` routing for an
    `if_condition` whose single child is a `get_answer`, mirroring
    `evaluateIfCondition` (`workflow-execution-view.tsx`). Real
    `TransactionTestCase` for the same reason as `RunWorkflowTests`/
    `ForEachDispatchTests` — the checkpointer's own psycopg connection."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("ifcond")
        self.workflow = make_agent_workflow(self.project, name="If test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _wire_if_condition(self, success_condition, response_value_key="status"):
        if_condition = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.IF_CONDITION,
            label="Check",
            config={"success_condition": success_condition},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=if_condition, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        child = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.GET_ANSWER,
            label="Check Answer",
            parent_node=if_condition,
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Check."}]},
                "response_value": {"key": response_value_key},
            },
        )
        true_target = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="OnTrue"
        )
        false_target = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="OnFalse"
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=if_condition, target_node=true_target, edge_type=WorkflowEdge.EdgeType.CONDITION_TRUE
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=if_condition, target_node=false_target, edge_type=WorkflowEdge.EdgeType.CONDITION_FALSE
        )
        return if_condition, child

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_condition_true_branch_taken_when_success_condition_met(self, mock_generate):
        mock_generate.return_value = {"status": "ok"}
        self._wire_if_condition({"operator": "equals", "value": "ok"})
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIn("OnTrue", final_state["node_outputs"])
        self.assertNotIn("OnFalse", final_state["node_outputs"])

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_condition_false_branch_taken_when_success_condition_not_met(self, mock_generate):
        mock_generate.return_value = {"status": "broken"}
        self._wire_if_condition({"operator": "equals", "value": "ok"})
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIn("OnFalse", final_state["node_outputs"])
        self.assertNotIn("OnTrue", final_state["node_outputs"])

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_missing_response_value_key_fails_the_run_loudly(self, mock_generate):
        mock_generate.return_value = {"status": "ok"}
        # response_value points at a key the real answer doesn't have.
        self._wire_if_condition({"operator": "equals", "value": "ok"}, response_value_key="missing_key")
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(IfConditionNotEvaluable):
            run_workflow(self.workflow, self.session, message_id=message.id)

    def test_execute_query_child_raises_unsupported_edge_type_at_compile(self):
        if_condition = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.IF_CONDITION, label="Check",
            config={"success_condition": {"operator": "equals", "value": "1"}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=if_condition, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.EXECUTE_QUERY, label="Query", parent_node=if_condition,
            config={"query_content": {"source": "manual", "text": "SELECT 1"}},
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)

    def test_if_condition_with_no_child_raises_at_compile(self):
        if_condition = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.IF_CONDITION, label="Check",
            config={"success_condition": {"operator": "equals", "value": "1"}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=if_condition, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)

    def test_if_condition_with_two_children_raises_at_compile(self):
        if_condition = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.IF_CONDITION, label="Check",
            config={"success_condition": {"operator": "equals", "value": "1"}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=if_condition, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="A", parent_node=if_condition,
            config={"prompt_builder": {"steps": []}},
        )
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="B", parent_node=if_condition,
            config={"prompt_builder": {"steps": []}},
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)

    def test_child_with_its_own_outgoing_edge_raises_at_compile(self):
        if_condition, child = self._wire_if_condition({"operator": "equals", "value": "ok"})
        other = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Other"
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=child, target_node=other, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)

    def test_if_condition_with_a_default_edge_raises_at_compile(self):
        if_condition, _ = self._wire_if_condition({"operator": "equals", "value": "ok"})
        other = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Elsewhere"
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=if_condition, target_node=other, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        with self.assertRaises(UnsupportedEdgeType):
            WorkflowCompiler(self.workflow).build(run)


class NodeRetryTests(TransactionTestCase):
    """A retryable ACTION node's `config.retry_policy` maps onto
    LangGraph's RetryPolicy: a flaky node that raises is retried up to
    max_attempts. Uses synthetic executors, same as WorkflowCompilerNodeRegistryTests,
    to prove the compiler's own retry wiring independent of real node functions."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("retry")
        self.workflow = make_agent_workflow(self.project, name="Retry test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _wire_flaky(self, retry_policy):
        # filter_relevant_items is a retryable ACTION type — used here purely as
        # a vehicle for a synthetic flaky executor.
        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS, label="Flaky",
            config={"retry_policy": retry_policy} if retry_policy else {},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=node, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        return node

    def _run_with(self, executor):
        executors = {WorkflowNode.NodeType.PROMPT: _prompt_node, WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS: executor}
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        graph = WorkflowCompiler(self.workflow, node_executors=executors).build(run).compile()
        return run, graph

    def test_a_flaky_node_succeeds_on_a_retry(self):
        self._wire_flaky({"max_attempts": 3, "backoff_seconds": 0})
        calls = {"n": 0}

        def flaky(state, node):
            calls["n"] += 1
            if calls["n"] < 2:
                raise RuntimeError("transient blip")
            return {"node_outputs": {node.label: GetAnswerOutput(kind="get_answer", answer={}, error="")}}

        run, graph = self._run_with(flaky)
        graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": [], "repeat_counts": {}})

        self.assertEqual(calls["n"], 2)  # failed once, then succeeded
        statuses = sorted(nr.status for nr in run.node_runs.filter(node_label="Flaky"))
        # One WorkflowNodeRun per attempt: a failed one and a completed one.
        self.assertIn(WorkflowNodeRun.Status.FAILED, statuses)
        self.assertIn(WorkflowNodeRun.Status.COMPLETED, statuses)

    def test_retries_are_bounded_by_max_attempts_then_the_run_fails(self):
        self._wire_flaky({"max_attempts": 2, "backoff_seconds": 0})
        calls = {"n": 0}

        def always_fail(state, node):
            calls["n"] += 1
            raise RuntimeError("permanently down")

        _run, graph = self._run_with(always_fail)
        with self.assertRaises(Exception):
            graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": [], "repeat_counts": {}})
        self.assertEqual(calls["n"], 2)  # exactly max_attempts, no more

    def test_without_a_retry_policy_a_failing_node_runs_once(self):
        self._wire_flaky(None)
        calls = {"n": 0}

        def always_fail(state, node):
            calls["n"] += 1
            raise RuntimeError("down")

        _run, graph = self._run_with(always_fail)
        with self.assertRaises(Exception):
            graph.invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": [], "repeat_counts": {}})
        self.assertEqual(calls["n"], 1)  # no retry

    def test_retry_policy_is_never_applied_to_a_pause_node(self):
        # §5's explicit guardrail: ask_user/project_intervention never retry a
        # pause that waits for a human — _retry_policy_for returns None even if
        # a hand-written config carried one.
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Ask",
            config={"retry_policy": {"max_attempts": 5, "backoff_seconds": 0}},
        )
        self.assertIsNone(_retry_policy_for(ask))
        # A real retryable ACTION with the same config *does* get a policy.
        flaky = self._wire_flaky({"max_attempts": 3, "backoff_seconds": 0})
        self.assertIsNotNone(_retry_policy_for(flaky))


class CallAgentTests(TransactionTestCase):
    """A call_agent node runs another workflow (same project,
    active) as a sub-workflow and binds its final Get Answer answer as its own
    output. Real TransactionTestCase for the checkpointer's own connection, as
    every run-level class here."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("callagent")
        self.workflow = make_agent_workflow(self.project, name="Parent")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _make_sub_workflow(self, name="Sub", status=WorkflowDefinition.Status.ACTIVE, with_final=True, with_ask_user=False):
        sub = make_agent_workflow(self.project, name=name, status=status)
        sub_prompt = sub.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)
        if with_ask_user:
            ask = WorkflowNode.objects.create(
                workflow=sub, node_type=WorkflowNode.NodeType.ASK_USER, label="Ask",
                config={"prompt_builder": {"steps": [{"type": "manual", "text": "Which?"}]},
                        "answer_mode": "single_choice", "choices_source": "static", "choices": ["a", "b"]},
            )
            WorkflowEdge.objects.create(workflow=sub, source_node=sub_prompt, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        if with_final:
            final = WorkflowNode.objects.create(
                workflow=sub, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Sub Final",
                config={"prompt_builder": {"steps": [{"type": "manual", "text": "Answer."}]}, "response_value": {"key": "verdict"}},
            )
            source = ask if with_ask_user else sub_prompt
            WorkflowEdge.objects.create(workflow=sub, source_node=source, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        return sub

    def _wire_call_agent(self, target_id):
        call = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CALL_AGENT, label="Delegate",
            config={"target_workflow_id": target_id} if target_id is not None else {},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=call, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        return call

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_call_agent_runs_the_subworkflow_and_binds_its_final_answer(self, mock_generate):
        mock_generate.return_value = {"verdict": "approved"}
        sub = self._make_sub_workflow()
        self._wire_call_agent(sub.id)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")

        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        # The call_agent node's output carries the sub-workflow's final answer.
        delegate_output = final_state["node_outputs"]["Delegate"]
        self.assertEqual(delegate_output["kind"], "get_answer")
        self.assertEqual(delegate_output["answer"], {"verdict": "approved"})
        self.assertEqual(delegate_output["response_value"], "approved")
        # The sub-workflow ran as a real child run, traceable via parent_run.
        child = WorkflowRun.objects.get(workflow=sub, parent_run=run)
        self.assertEqual(child.status, WorkflowRun.Status.COMPLETED)
        self.assertNotEqual(child.langgraph_thread_id, run.langgraph_thread_id)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_a_downstream_node_can_reference_the_call_agent_result(self, mock_generate):
        # The parent's own final Get Answer references Delegate's output via a
        # workflow_input step — proving a call_agent result flows like any node's.
        mock_generate.side_effect = [{"verdict": "ship it"}, {"summary": "done"}]
        sub = self._make_sub_workflow()
        call = self._wire_call_agent(sub.id)
        parent_final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Parent Final",
            config={"prompt_builder": {"steps": [
                {"type": "workflow_input", "nodeType": "call_agent", "nodeLabel": "Delegate"},
            ]}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=call, target_node=parent_final, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")

        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertIn("Parent Final", final_state["node_outputs"])

    def test_call_agent_with_no_target_fails_the_run(self):
        self._wire_call_agent(None)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(CallAgentError):
            run_workflow(self.workflow, self.session, message_id=message.id)

    def test_call_agent_targeting_an_inactive_workflow_fails_the_run(self):
        sub = self._make_sub_workflow(status=WorkflowDefinition.Status.DRAFT)
        self._wire_call_agent(sub.id)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(CallAgentError):
            run_workflow(self.workflow, self.session, message_id=message.id)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_a_subworkflow_that_pauses_fails_explicitly(self, mock_generate):
        mock_generate.return_value = {"verdict": "x"}
        sub = self._make_sub_workflow(with_ask_user=True)
        self._wire_call_agent(sub.id)
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(CallAgentError):
            run_workflow(self.workflow, self.session, message_id=message.id)


class ProjectInterventionTests(TransactionTestCase):
    """A project_intervention really pauses the run
    (interrupt()) and resume_workflow continues it. Real TransactionTestCase
    for the same reason as RunWorkflowTests (the checkpointer's own
    connection)."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("intervention")
        self.workflow = make_agent_workflow(self.project, name="Intervention test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _wire_intervention(self):
        review = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.PROJECT_INTERVENTION, label="Review",
            config={"intervention_mode": "approve_reject", "instructions": "Approve before continuing."},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=review, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        return review

    def test_run_pauses_at_project_intervention_then_resume_completes_it(self):
        self._wire_intervention()
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, paused_state = run_workflow(self.workflow, self.session, message_id=message.id)

        # Paused, not completed — the interrupt() surfaced its payload.
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        self.assertIn("__interrupt__", paused_state)
        interrupt_value = paused_state["__interrupt__"][0].value
        self.assertEqual(interrupt_value["node_label"], "Review")
        self.assertEqual(interrupt_value["intervention_mode"], "approve_reject")
        # No paused tracking row left behind (the node re-runs on resume).
        self.assertEqual(run.node_runs.filter(node_label="Review").count(), 0)

        # Resume with a reviewer decision -> completes, decision recorded.
        run, final_state = resume_workflow(run, {"decision": "approve", "edited_payload": {"x": 1}})
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        output = final_state["node_outputs"]["Review"]
        self.assertEqual(output["kind"], "project_intervention")
        self.assertEqual(output["decision"], "approve")
        self.assertEqual(output["edited_payload"], {"x": 1})
        # The completed run now has a real node run for the intervention.
        self.assertEqual(run.node_runs.get(node_label="Review").status, WorkflowNodeRun.Status.COMPLETED)

    def test_a_bare_string_resume_is_normalized_to_a_decision(self):
        self._wire_intervention()
        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, _ = run_workflow(self.workflow, self.session, message_id=message.id)
        run, final_state = resume_workflow(run, "reject")
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(final_state["node_outputs"]["Review"]["decision"], "reject")


class AskUserTests(TransactionTestCase):
    """The ask_user node pauses for the chat user (the same
    interrupt() primitive as project_intervention), surfaces its question +
    resolved choices, and its answer is referenceable downstream."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("askuser")
        self.workflow = make_agent_workflow(self.project, name="Ask user test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def test_pauses_with_question_and_static_choices_then_answer_flows_downstream(self):
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Pick a table",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Which table do you mean?"}]},
                "answer_mode": "single_choice",
                "choices_source": "static",
                "choices": ["orders", "products"],
            },
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, paused_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        prompt = paused_state["__interrupt__"][0].value
        self.assertEqual(prompt["question"], "Which table do you mean?")
        self.assertEqual(prompt["answer_mode"], "single_choice")
        self.assertEqual(prompt["choices"], ["orders", "products"])

        # The user answers -> UserAnswerOutput, referenceable downstream.
        run, final_state = resume_workflow(run, {"answer": "orders"})
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        output = final_state["node_outputs"]["Pick a table"]
        self.assertEqual(output["kind"], "ask_user")
        self.assertEqual(output["answer"], "orders")
        self.assertEqual(output["text"], "orders")

    def test_choice_mode_without_an_explicit_choices_source_defaults_to_static(self):
        # Regression guard: the Studio inspector *shows*
        # "static" as the default choices_source but only writes the key once
        # the dropdown is actually changed — so a real node authored with a
        # choice mode + a typed list arrives with `choices` set and
        # `choices_source` absent. That must still surface the list, not an
        # empty set (which made ask_user look like it did nothing).
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Pick",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "this is a test question"}]},
                "answer_mode": "single_choice",
                "choices": ["A", "B", "C"],
                # no choices_source key at all — the buggy real-world shape
            },
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, paused_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        prompt = paused_state["__interrupt__"][0].value
        self.assertEqual(prompt["choices"], ["A", "B", "C"])

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_the_users_answer_resolves_in_a_downstream_get_answer_prompt(self, mock_generate):
        mock_generate.return_value = {"final": "done"}
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Which one",
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Which one?"}]}, "answer_mode": "free_text"},
        )
        final = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label="Final",
            config={"prompt_builder": {"steps": [
                {"type": "manual", "text": "The user chose:"},
                {"type": "workflow_input", "nodeType": "ask_user", "nodeLabel": "Which one"},
            ]}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=ask, target_node=final, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, _ = run_workflow(self.workflow, self.session, message_id=message.id)
        run, _ = resume_workflow(run, "the blue widget")
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        sent_prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertEqual(sent_prompt, "The user chose:\nthe blue widget")

    @patch("apps.agents_runtime.interventions.generate_structured")
    def test_llm_generated_choices_are_resolved_before_the_pause(self, mock_generate):
        mock_generate.return_value = {"choices": ["red", "green", "blue"]}
        ask = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.ASK_USER, label="Colour",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Pick a colour."}]},
                "answer_mode": "single_choice", "choices_source": "llm_generated",
            },
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=self.prompt_node, target_node=ask, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, paused_state = run_workflow(self.workflow, self.session, message_id=message.id)
        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.PAUSED)
        # The LLM was called once, before the pause, to freeze the choices.
        mock_generate.assert_called_once()
        self.assertEqual(paused_state["__interrupt__"][0].value["choices"], ["red", "green", "blue"])


class RepeatUntilCycleTests(TransactionTestCase):
    """`repeat_until`, the only node type that compiles to a real
    cycle. The proof bar: a body that genuinely runs N times against a
    changing answer, exits the moment its condition is met, and fails loudly
    at its cap rather than ever spinning unbounded. Real
    `TransactionTestCase` for the same reason as every other run-level class
    here — the checkpointer's own psycopg connection."""

    serialized_rollback = True

    def setUp(self):
        _, self.user, self.project = make_project("repeatuntil")
        self.workflow = make_agent_workflow(self.project, name="Repeat test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.prompt_node = self.workflow.nodes.get(node_type=WorkflowNode.NodeType.PROMPT)

    def _make_repeat_until(self, max_iterations=5, repeat_condition=None):
        config = {"max_iterations": max_iterations}
        if repeat_condition is not None:
            config["repeat_condition"] = repeat_condition
        repeat_until = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.REPEAT_UNTIL, label="Until good", config=config,
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=repeat_until,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        return repeat_until

    def _make_body_answer(self, repeat_until, label="Attempt", response_value_key="status"):
        return WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.GET_ANSWER, label=label,
            parent_node=repeat_until,
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Try again."}]},
                "response_value": {"key": response_value_key},
            },
        )

    def _wire_loop(self, repeat_until, entry_node, tail_node=None, exit_node=None):
        """The three edges that make a loop: in to the body entry, the
        loop_body back-edge from the tail, and (optionally) the exit."""
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=repeat_until, target_node=entry_node,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=tail_node or entry_node, target_node=repeat_until,
            edge_type=WorkflowEdge.EdgeType.LOOP_BODY,
        )
        if exit_node is not None:
            WorkflowEdge.objects.create(
                workflow=self.workflow, source_node=repeat_until, target_node=exit_node,
                edge_type=WorkflowEdge.EdgeType.DEFAULT,
            )

    def _build(self):
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        return WorkflowCompiler(self.workflow).build(run)

    # --- the real cycle ---------------------------------------------------

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_body_repeats_until_the_condition_is_met_then_exits(self, mock_generate):
        # Three real passes: the answer only becomes "ok" on the third, so
        # the body must genuinely run three times — not once, not forever.
        mock_generate.side_effect = [{"status": "retry"}, {"status": "retry"}, {"status": "ok"}]
        repeat_until = self._make_repeat_until(max_iterations=5, repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        after = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="After",
        )
        self._wire_loop(repeat_until, attempt, exit_node=after)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(mock_generate.call_count, 3)
        self.assertEqual(final_state["repeat_counts"]["Until good"], 3)
        # One WorkflowNodeRun row per body *pass*, not one per node.
        self.assertEqual(run.node_runs.filter(node_label="Attempt").count(), 3)
        # The loop left through its exit edge, and the surviving output is
        # the last pass's (replace-by-default, no accumulator).
        self.assertIn("After", final_state["node_outputs"])
        self.assertEqual(final_state["node_outputs"]["Attempt"]["response_value"], "ok")

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_condition_met_on_the_very_first_pass_still_runs_the_body_once(self, mock_generate):
        # The condition is evaluated against the tail answer, which doesn't
        # exist before the body has run — so the body always runs at least
        # once, never zero times.
        mock_generate.side_effect = [{"status": "ok"}]
        repeat_until = self._make_repeat_until(max_iterations=5, repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(mock_generate.call_count, 1)
        self.assertEqual(final_state["repeat_counts"]["Until good"], 1)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_cap_reached_without_the_condition_fails_the_run_loudly(self, mock_generate):
        # §7's guardrail: a loop that would never converge stops at the cap
        # with an explicit failure — never a silent exit, never a spin.
        mock_generate.return_value = {"status": "never"}
        repeat_until = self._make_repeat_until(max_iterations=3, repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(RepeatUntilExceededCap):
            run_workflow(self.workflow, self.session, message_id=message.id)

        run = WorkflowRun.objects.filter(workflow=self.workflow).latest("id")
        self.assertEqual(run.status, WorkflowRun.Status.FAILED)
        # Exactly the cap's worth of body passes, no more.
        self.assertEqual(mock_generate.call_count, 3)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_an_unconfigured_condition_is_simply_never_met_and_stops_at_the_cap(self, mock_generate):
        # Never an infinite loop, even with nothing to evaluate — the cap is
        # the backstop, and it fails rather than exiting silently.
        mock_generate.return_value = {"status": "whatever"}
        repeat_until = self._make_repeat_until(max_iterations=2, repeat_condition=None)
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        with self.assertRaises(RepeatUntilExceededCap):
            run_workflow(self.workflow, self.session, message_id=message.id)
        self.assertEqual(mock_generate.call_count, 2)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_a_multi_node_body_runs_in_its_own_edge_order_every_pass(self, mock_generate):
        # Unlike a for_each body (parallel fan-out, edges ignored), a
        # repeat_until body is a real subgraph wired by its own edges.
        mock_generate.side_effect = [
            {"draft": "d1"}, {"status": "retry"},
            {"draft": "d2"}, {"status": "ok"},
        ]
        repeat_until = self._make_repeat_until(max_iterations=5, repeat_condition={"operator": "equals", "value": "ok"})
        draft = self._make_body_answer(repeat_until, label="Draft", response_value_key="draft")
        review = self._make_body_answer(repeat_until, label="Review", response_value_key="status")
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=draft, target_node=review, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        self._wire_loop(repeat_until, draft, tail_node=review)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(final_state["repeat_counts"]["Until good"], 2)
        self.assertEqual(run.node_runs.filter(node_label="Draft").count(), 2)
        self.assertEqual(run.node_runs.filter(node_label="Review").count(), 2)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_two_loops_in_one_workflow_keep_separate_counters(self, mock_generate):
        mock_generate.side_effect = [{"status": "ok"}, {"status": "retry"}, {"status": "ok"}]
        first = self._make_repeat_until(max_iterations=5, repeat_condition={"operator": "equals", "value": "ok"})
        first.label = "First"
        first.save(update_fields=["label"])
        first_body = self._make_body_answer(first, label="FirstAttempt")
        second = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.REPEAT_UNTIL, label="Second",
            config={"max_iterations": 5, "repeat_condition": {"operator": "equals", "value": "ok"}},
        )
        second_body = self._make_body_answer(second, label="SecondAttempt")
        self._wire_loop(first, first_body, exit_node=second)
        self._wire_loop(second, second_body)

        message = AgentChatMessage.objects.create(session=self.session, role="user", content="go")
        run, final_state = run_workflow(self.workflow, self.session, message_id=message.id)

        run.refresh_from_db()
        self.assertEqual(run.status, WorkflowRun.Status.COMPLETED)
        self.assertEqual(final_state["repeat_counts"], {"First": 1, "Second": 2})

    # --- compile-time structural guards ----------------------------------

    def test_missing_back_edge_raises_at_compile(self):
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=repeat_until, target_node=attempt,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_back_edge_from_a_non_get_answer_body_node_raises_at_compile(self):
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        attempt = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Plain",
            parent_node=repeat_until, config={"input_type": "text", "text": "x"},
        )
        self._wire_loop(repeat_until, attempt)
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_empty_body_raises_at_compile(self):
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        after = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="After",
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=repeat_until, target_node=after, edge_type=WorkflowEdge.EdgeType.DEFAULT
        )
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_missing_max_iterations_raises_at_compile(self):
        # Mandatory with no default — a loop is never unbounded.
        repeat_until = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.REPEAT_UNTIL, label="Until good",
            config={"repeat_condition": {"operator": "equals", "value": "ok"}},
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=repeat_until,
            edge_type=WorkflowEdge.EdgeType.DEFAULT,
        )
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_body_node_leading_nowhere_raises_instead_of_ending_the_run(self):
        # A dead-end body node would otherwise wire the *whole run* to END
        # from inside the loop — an unfinished graph, refused loudly.
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        self._make_body_answer(repeat_until, label="Orphan")
        self._wire_loop(repeat_until, attempt)
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_nested_container_inside_a_repeat_until_raises_at_compile(self):
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.FOR_EACH, label="Inner",
            parent_node=repeat_until, config={},
        )
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)
        with self.assertRaises(UnsupportedLoopBody):
            self._build()

    def test_non_default_outgoing_edge_from_a_repeat_until_raises_at_compile(self):
        repeat_until = self._make_repeat_until(repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)
        after = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="After",
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=repeat_until, target_node=after,
            edge_type=WorkflowEdge.EdgeType.ON_SUCCESS,
        )
        with self.assertRaises(UnsupportedEdgeType):
            self._build()

    def test_a_loop_body_edge_outside_any_repeat_until_still_raises(self):
        # The narrowing is exactly one shape — every other loop_body edge
        # stays unsupported.
        target = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="T",
        )
        WorkflowEdge.objects.create(
            workflow=self.workflow, source_node=self.prompt_node, target_node=target,
            edge_type=WorkflowEdge.EdgeType.LOOP_BODY,
        )
        with self.assertRaises(UnsupportedEdgeType):
            self._build()

    def test_recursion_limit_is_raised_above_the_loops_worst_case(self):
        repeat_until = self._make_repeat_until(max_iterations=40, repeat_condition={"operator": "equals", "value": "ok"})
        attempt = self._make_body_answer(repeat_until)
        self._wire_loop(repeat_until, attempt)
        run = WorkflowRun.objects.create(workflow=self.workflow, session=self.session)
        compiler = WorkflowCompiler(self.workflow)
        compiler.build(run)
        # Comfortably clears 40 passes' worth of super-steps, so the
        # max_iterations cap — not LangGraph's own limit — stops the loop.
        self.assertGreater(compiler.recursion_limit, 40 * 2)
