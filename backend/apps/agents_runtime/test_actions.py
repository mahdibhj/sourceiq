from unittest.mock import patch

from django.test import TestCase

from apps.agents_studio.models import WorkflowNode
from apps.agents_workspace.models import AgentChatMessage, AgentChatMessageExecuteQuery, AgentChatMessageGetAnswer, AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project
from apps.catalog.models import DsColumn, DsTable
from apps.llm.client import LLMError

from .actions import _inert_placeholder_node, execute_query_node, get_answer_node
from .inputs_outputs import NotYetSupported, catalog_data_node, custom_input_node, document_node


class ActionsNodeTestsBase(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("actions")
        self.workflow = make_agent_workflow(self.project, name="Actions test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.message = AgentChatMessage.objects.create(session=self.session, role="user", content="real message text")

    def state(self, node_outputs=None, loop_stack=None):
        return {
            "node_outputs": node_outputs or {},
            "trigger": {"session_id": self.session.id, "message_id": self.message.id},
            "loop_stack": loop_stack or [],
        }

    def node(self, node_type, label="Node", config=None):
        return WorkflowNode.objects.create(workflow=self.workflow, node_type=node_type, label=label, config=config or {})


class GetAnswerNodeTests(ActionsNodeTestsBase):
    @patch("apps.agents_runtime.actions.generate_structured")
    def test_empty_prompt_never_calls_the_llm_and_reports_no_error(self, mock_generate):
        node = self.node(WorkflowNode.NodeType.GET_ANSWER, config={"prompt_builder": {"steps": []}})
        result = get_answer_node(self.state(), node)
        mock_generate.assert_not_called()
        output = result["node_outputs"]["Node"]
        self.assertEqual(output, {"kind": "get_answer", "answer": {}, "error": "", "response_value": None})
        self.assertEqual(AgentChatMessageGetAnswer.objects.count(), 0)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_manual_step_calls_the_llm_and_caches_the_result(self, mock_generate):
        mock_generate.return_value = {"revenue": 1000}
        node = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Summarize revenue."}]}},
        )
        result = get_answer_node(self.state(), node)

        mock_generate.assert_called_once()
        self.assertEqual(mock_generate.call_args.kwargs["prompt"], "Summarize revenue.")
        self.assertEqual(
            result["node_outputs"]["Node"],
            {"kind": "get_answer", "answer": {"revenue": 1000}, "error": "", "response_value": None},
        )

        cached = AgentChatMessageGetAnswer.objects.get(message=self.message, node_id=node.id, loop_index=None)
        self.assertEqual(cached.answer, {"revenue": 1000})
        self.assertEqual(cached.error, "")

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_llm_error_is_cached_and_returned_as_an_error_not_raised(self, mock_generate):
        mock_generate.side_effect = LLMError("No active LLM provider configured for this project.")
        node = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={"prompt_builder": {"steps": [{"type": "manual", "text": "Hi"}]}},
        )
        result = get_answer_node(self.state(), node)  # must not raise

        output = result["node_outputs"]["Node"]
        self.assertIn("No active LLM provider", output["error"])
        cached = AgentChatMessageGetAnswer.objects.get(message=self.message, node_id=node.id, loop_index=None)
        self.assertIn("No active LLM provider", cached.error)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_answer_structure_step_matches_the_frontends_own_wording(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        node = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {"steps": [{"type": "answer_structure"}]},
                "answer_expected_structure": {"ok": "boolean"},
            },
        )
        get_answer_node(self.state(), node)
        sent_prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertIn("Return your final answer strictly as JSON", sent_prompt)
        self.assertIn('"ok": "boolean"', sent_prompt)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_workflow_input_step_resolves_variable_and_document_content_from_state(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        var_node = self.node(WorkflowNode.NodeType.CUSTOM_INPUT, label="Var", config={"input_type": "manual_entry"})
        doc_node = self.node(WorkflowNode.NodeType.DOCUMENT, label="Doc")
        node_outputs = {}
        node_outputs.update(custom_input_node(self.state(), var_node)["node_outputs"])
        node_outputs.update(document_node(self.state(), doc_node)["node_outputs"])

        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {
                    "steps": [
                        {"type": "workflow_input", "nodeType": "custom_input", "nodeLabel": "Var"},
                        {"type": "workflow_input", "nodeType": "document", "nodeLabel": "Doc"},
                    ]
                }
            },
        )
        get_answer_node(self.state(node_outputs), get_answer)
        sent_prompt = mock_generate.call_args.kwargs["prompt"]
        self.assertEqual(sent_prompt, "real message text\nreal message text")

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_workflow_input_step_resolves_catalog_data_content_into_the_prompt(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        catalog_node = self.node(
            WorkflowNode.NodeType.CATALOG_DATA, label="Catalog", config={"catalog_data_groups": ["tables"]}
        )
        node_outputs = catalog_data_node(self.state(), catalog_node)["node_outputs"]

        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {
                    "steps": [{"type": "workflow_input", "nodeType": "catalog_data", "nodeLabel": "Catalog", "catalogGroup": "tables"}]
                }
            },
        )
        get_answer_node(self.state(node_outputs), get_answer)
        sent_prompt = mock_generate.call_args.kwargs["prompt"]

        # The resolved catalog content — the "tables" group re-wrapped as a
        # single-key JSON dict — lands in the built prompt (a workflow_input
        # step reads state["node_outputs"] rather than re-scanning the graph).
        self.assertIn('"tables"', sent_prompt)
        self.assertIn("orders", sent_prompt)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_workflow_input_step_resolves_the_current_loop_items_own_attribute(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        loop_stack = [{"node_label": "Loop", "index": 1, "item": {"q": "profit"}}]
        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {
                    "steps": [{"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"}]
                }
            },
        )
        get_answer_node(self.state(loop_stack=loop_stack), get_answer)
        self.assertEqual(mock_generate.call_args.kwargs["prompt"], "profit")

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_workflow_input_step_referencing_a_different_for_each_resolves_to_nothing(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        # This node isn't nested in "Loop" at all (empty loop_stack) — a step
        # can't reference an unrelated ForEach.
        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {
                    "steps": [
                        {"type": "manual", "text": "Context:"},
                        {"type": "workflow_input", "nodeType": "for_each", "nodeLabel": "Loop", "loopItemAttribute": "q"},
                    ]
                }
            },
        )
        get_answer_node(self.state(), get_answer)
        self.assertEqual(mock_generate.call_args.kwargs["prompt"], "Context:")

    def test_workflow_input_step_referencing_a_loop_accumulator_raises_not_yet_supported(self):
        node_outputs = {"All SQL": {"kind": "loop_accumulator", "by_index": {}}}
        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {"steps": [{"type": "workflow_input", "nodeType": "custom_input", "nodeLabel": "All SQL"}]}
            },
        )
        with self.assertRaises(NotYetSupported):
            get_answer_node(self.state(node_outputs), get_answer)

    @patch("apps.agents_runtime.actions.generate_structured")
    def test_workflow_input_step_with_stale_node_type_resolves_to_nothing(self, mock_generate):
        mock_generate.return_value = {"ok": True}
        # The step still says "custom_input", but the label now belongs to a
        # differently-kinded output — a dangling reference, handled by
        # degrading gracefully.
        node_outputs = {"Var": {"kind": "catalog_data", "data": {}, "groups": [], "filtered": False, "datasource_id": 1}}
        get_answer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            config={
                "prompt_builder": {
                    "steps": [
                        {"type": "manual", "text": "Context:"},
                        {"type": "workflow_input", "nodeType": "custom_input", "nodeLabel": "Var"},
                    ]
                }
            },
        )
        get_answer_node(self.state(node_outputs), get_answer)
        self.assertEqual(mock_generate.call_args.kwargs["prompt"], "Context:")


class ExecuteQueryNodeTests(ActionsNodeTestsBase):
    @patch("apps.agents_runtime.actions.run_read_only_query")
    def test_manual_query_content_runs_and_caches_the_result(self, mock_run_query):
        mock_run_query.return_value = {"columns": ["id"], "rows": [[1], [2]], "row_count": 2, "truncated": False}
        node = self.node(
            WorkflowNode.NodeType.EXECUTE_QUERY, config={"query_content": {"source": "manual", "text": "SELECT id FROM orders"}}
        )
        result = execute_query_node(self.state(), node)

        mock_run_query.assert_called_once_with(self.datasource, "SELECT id FROM orders")
        output = result["node_outputs"]["Node"]
        self.assertEqual(output["result"]["row_count"], 2)
        self.assertEqual(output["error"], "")
        cached = AgentChatMessageExecuteQuery.objects.get(message=self.message, node_id=node.id, loop_index=None)
        self.assertEqual(cached.result["row_count"], 2)

    @patch("apps.agents_runtime.actions.run_read_only_query")
    def test_empty_manual_query_content_never_runs(self, mock_run_query):
        node = self.node(WorkflowNode.NodeType.EXECUTE_QUERY, config={"query_content": {"source": "manual", "text": "   "}})
        result = execute_query_node(self.state(), node)
        mock_run_query.assert_not_called()
        self.assertEqual(result["node_outputs"]["Node"], {"kind": "execute_query", "query": "", "result": None, "error": ""})
        self.assertEqual(AgentChatMessageExecuteQuery.objects.count(), 0)

    @patch("apps.agents_runtime.actions.run_read_only_query")
    def test_query_error_is_cached_and_returned_as_an_error_not_raised(self, mock_run_query):
        mock_run_query.side_effect = Exception('relation "orders" does not exist')
        node = self.node(WorkflowNode.NodeType.EXECUTE_QUERY, config={"query_content": {"source": "manual", "text": "SELECT * FROM orders"}})
        result = execute_query_node(self.state(), node)  # must not raise

        output = result["node_outputs"]["Node"]
        self.assertIn("does not exist", output["error"])
        self.assertIsNone(output["result"])
        cached = AgentChatMessageExecuteQuery.objects.get(message=self.message, node_id=node.id, loop_index=None)
        self.assertIn("does not exist", cached.error)

    @patch("apps.agents_runtime.actions.run_read_only_query")
    @patch("apps.agents_runtime.actions.generate_structured")
    def test_response_value_source_uses_the_real_get_answer_output_not_a_stale_snapshot(self, mock_generate, mock_run_query):
        # The whole point of "Response Value": the SQL actually run is the linked Get
        # Answer node's *real* answer for this message, never a stale
        # config-time sample.
        mock_generate.return_value = {"sql": "SELECT * FROM real_table"}
        mock_run_query.return_value = {"columns": [], "rows": [], "row_count": 0, "truncated": False}

        sql_writer = self.node(
            WorkflowNode.NodeType.GET_ANSWER,
            label="SQL Writer",
            config={
                "prompt_builder": {"steps": [{"type": "manual", "text": "Write a query."}]},
                "response_value": {"key": "sql"},
            },
        )
        answer_result = get_answer_node(self.state(), sql_writer)
        self.assertEqual(answer_result["node_outputs"]["SQL Writer"]["response_value"], "SELECT * FROM real_table")

        execute_query = self.node(
            WorkflowNode.NodeType.EXECUTE_QUERY,
            config={"query_content": {"source": "response_value", "nodeLabel": "SQL Writer"}},
        )
        result = execute_query_node(self.state(answer_result["node_outputs"]), execute_query)

        mock_run_query.assert_called_once_with(self.datasource, "SELECT * FROM real_table")
        self.assertEqual(result["node_outputs"]["Node"]["query"], "SELECT * FROM real_table")

    @patch("apps.agents_runtime.actions.run_read_only_query")
    def test_response_value_source_reads_a_looped_get_answers_own_iteration_from_its_accumulator(self, mock_run_query):
        # Regression guard: a nested get_answer's node_outputs entry is a
        # LoopAccumulator, not a plain GetAnswerOutput — a resolution that
        # assumed the latter would silently never run the query at all
        # (kind != "get_answer" always true).
        mock_run_query.return_value = {"columns": [], "rows": [], "row_count": 0, "truncated": False}
        node_outputs = {
            "SQL Writer": {
                "kind": "loop_accumulator",
                "by_index": {
                    0: {"kind": "get_answer", "answer": {"sql": "SELECT 1"}, "error": "", "response_value": "SELECT 1"},
                    1: {"kind": "get_answer", "answer": {"sql": "SELECT 2"}, "error": "", "response_value": "SELECT 2"},
                },
            }
        }
        execute_query = self.node(
            WorkflowNode.NodeType.EXECUTE_QUERY,
            config={"query_content": {"source": "response_value", "nodeLabel": "SQL Writer"}},
        )
        loop_stack = [{"node_label": "Loop", "index": 1, "item": {}}]
        result = execute_query_node(self.state(node_outputs, loop_stack=loop_stack), execute_query)

        mock_run_query.assert_called_once_with(self.datasource, "SELECT 2")
        self.assertEqual(result["node_outputs"]["Node"]["query"], "SELECT 2")


class InertPlaceholderNodeTests(ActionsNodeTestsBase):
    """The generic inert executor writes nothing at all — kept for any future
    compile-but-do-nothing node type. No node type is wired to it:
    `filter_relevant_items`/`chunk_input` have real executors
    (`transforms.py`), registered below."""

    def test_writes_nothing_at_all(self):
        node = self.node(WorkflowNode.NodeType.GROUP, label="Inert")
        self.assertEqual(_inert_placeholder_node(self.state(), node), {})

    def test_filter_and_chunk_are_wired_to_their_real_executors(self):
        from .actions import ACTIONS_EXECUTORS
        from .transforms import chunk_input_node, filter_relevant_items_node

        self.assertIs(ACTIONS_EXECUTORS[WorkflowNode.NodeType.FILTER_RELEVANT_ITEMS], filter_relevant_items_node)
        self.assertIs(ACTIONS_EXECUTORS[WorkflowNode.NodeType.CHUNK_INPUT], chunk_input_node)
