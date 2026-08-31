from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from apps.agents_studio.models import WorkflowEdge, WorkflowNode
from apps.agents_workspace.models import AgentChatAttachment, AgentChatMessage, AgentChatSession
from apps.agents_workspace.tests import make_agent_workflow, make_datasource, make_project
from apps.catalog.models import DsColumn, DsTable

from .inputs_outputs import (
    NotYetSupported,
    catalog_data_node,
    custom_input_node,
    document_node,
    json_extraction_node,
)


class InputsOutputsNodeTestsBase(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("io")
        self.workflow = make_agent_workflow(self.project, name="IO test")
        self.datasource = make_datasource(self.project, self.user)
        self.session = AgentChatSession.objects.create(
            project=self.project, workflow=self.workflow, datasource=self.datasource, created_by=self.user
        )
        self.message = AgentChatMessage.objects.create(session=self.session, role="user", content="Hello agent")

    def state(self, loop_stack=None, node_outputs=None):
        return {
            "node_outputs": node_outputs or {},
            "trigger": {"session_id": self.session.id, "message_id": self.message.id},
            "loop_stack": loop_stack or [],
        }


class DocumentNodeTests(InputsOutputsNodeTestsBase):
    def test_no_attachments(self):
        node = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.DOCUMENT, label="Doc")
        result = document_node(self.state(), node)
        self.assertEqual(result["node_outputs"]["Doc"]["attachments"], [])
        self.assertEqual(result["node_outputs"]["Doc"]["text"], "Hello agent")

    def test_real_attachments_referenced_by_id(self):
        attachment = AgentChatAttachment.objects.create(
            message=self.message, file=SimpleUploadedFile("report.pdf", b"data"), original_filename="report.pdf"
        )
        node = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.DOCUMENT, label="Doc")
        result = document_node(self.state(), node)
        self.assertEqual(result["node_outputs"]["Doc"]["attachments"], [{"kind": "attachment", "id": attachment.id}])
        self.assertEqual(result["node_outputs"]["Doc"]["text"], "Hello agent")


class CatalogDataNodeTests(InputsOutputsNodeTestsBase):
    def test_exports_configured_groups(self):
        table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        DsColumn.objects.create(ds_table=table, name="id", is_primary_key=True)
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CATALOG_DATA,
            label="Catalog",
            config={"catalog_data_groups": ["tables"]},
        )
        result = catalog_data_node(self.state(), node)
        output = result["node_outputs"]["Catalog"]
        self.assertEqual(output["groups"], ["tables"])
        self.assertFalse(output["filtered"])
        self.assertIn("orders", [t["table_name"] for t in output["data"]["tables"]])

    def test_filter_enabled_raises_not_yet_supported(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CATALOG_DATA,
            label="Catalog",
            config={
                "catalog_data_groups": ["tables"],
                "filter": {"enabled": True, "field": "table_id", "operator": "in"},
            },
        )
        with self.assertRaises(NotYetSupported):
            catalog_data_node(self.state(), node)

    def test_filter_disabled_does_not_raise(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CATALOG_DATA,
            label="Catalog",
            config={"catalog_data_groups": ["tables"], "filter": {"enabled": False}},
        )
        result = catalog_data_node(self.state(), node)  # must not raise
        self.assertIn("Catalog", result["node_outputs"])

    def test_filter_narrows_records_when_connected_to_a_direct_sibling_json_extraction(self):
        # The canonical shape: catalog_data and its filtering json_extraction both
        # nested directly in the same for_each, filtered per-iteration via
        # the connected node's own LoopAccumulator.
        table_kept = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        table_dropped = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="products")
        for_each = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.FOR_EACH, label="Loop")
        json_extraction = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract", parent_node=for_each,
        )
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CATALOG_DATA,
            label="Catalog",
            parent_node=for_each,
            config={
                "catalog_data_groups": ["tables"],
                "filter": {"enabled": True, "field": "table_id", "operator": "in"},
            },
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=json_extraction, target_node=node, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        loop_stack = [{"node_label": "Loop", "index": 1, "item": {}}]
        node_outputs = {
            "Extract": {
                "kind": "loop_accumulator",
                "by_index": {
                    0: {"kind": "json_extraction", "value": [table_dropped.id]},
                    1: {"kind": "json_extraction", "value": [table_kept.id]},
                },
            }
        }
        result = catalog_data_node(self.state(node_outputs=node_outputs, loop_stack=loop_stack), node)
        output = result["node_outputs"]["Catalog"]
        self.assertTrue(output["filtered"])
        self.assertEqual([t["table_name"] for t in output["data"]["tables"]], ["orders"])

    def test_filter_connected_to_a_json_extraction_in_a_different_for_each_raises_not_yet_supported(self):
        other_for_each = WorkflowNode.objects.create(workflow=self.workflow, node_type=WorkflowNode.NodeType.FOR_EACH, label="Other")
        json_extraction = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract", parent_node=other_for_each,
        )
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.CATALOG_DATA,
            label="Catalog",
            config={"catalog_data_groups": ["tables"], "filter": {"enabled": True, "field": "table_id", "operator": "in"}},
        )
        WorkflowEdge.objects.create(workflow=self.workflow, source_node=json_extraction, target_node=node, edge_type=WorkflowEdge.EdgeType.DEFAULT)

        loop_stack = [{"node_label": "Other", "index": 0, "item": {}}]
        node_outputs = {"Extract": {"kind": "loop_accumulator", "by_index": {0: {"kind": "json_extraction", "value": []}}}}
        with self.assertRaises(NotYetSupported):
            catalog_data_node(self.state(node_outputs=node_outputs, loop_stack=loop_stack), node)


class CustomInputNodeTests(InputsOutputsNodeTestsBase):
    def test_url_manual_entry_prompt_input_all_resolve_to_message_text(self):
        for input_type in ("url", "manual_entry", "prompt_input"):
            node = WorkflowNode.objects.create(
                workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label=f"Var-{input_type}",
                config={"input_type": input_type},
            )
            result = custom_input_node(self.state(), node)
            output = result["node_outputs"][f"Var-{input_type}"]
            self.assertEqual(output["text"], "Hello agent")
            self.assertEqual(output["input_type"], input_type)

    def test_incremental_raises_not_yet_supported(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.CUSTOM_INPUT, label="Var", config={"input_type": "incremental"}
        )
        with self.assertRaises(NotYetSupported):
            custom_input_node(self.state(), node)


class JsonExtractionNodeTests(InputsOutputsNodeTestsBase):
    def test_extracts_from_current_loop_item(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow,
            node_type=WorkflowNode.NodeType.JSON_EXTRACTION,
            label="Extract",
            config={"extract_attribute": {"key": "name"}},
        )
        loop_stack = [{"node_label": "Loop", "index": 2, "item": {"name": "orders", "id": 5}}]
        result = json_extraction_node(self.state(loop_stack=loop_stack), node)
        self.assertEqual(result["node_outputs"]["Extract"]["value"], "orders")

    def test_no_loop_stack_resolves_to_none(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract",
            config={"extract_attribute": {"key": "name"}},
        )
        result = json_extraction_node(self.state(), node)
        self.assertIsNone(result["node_outputs"]["Extract"]["value"])

    def test_missing_key_resolves_to_none(self):
        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract", config={}
        )
        loop_stack = [{"node_label": "Loop", "index": 0, "item": {"name": "orders"}}]
        result = json_extraction_node(self.state(loop_stack=loop_stack), node)
        self.assertIsNone(result["node_outputs"]["Extract"]["value"])

    def test_reads_the_innermost_loop_stack_frame(self):
        # Nested loops (even though nested-loop *accumulation* is deferred)
        # — extraction itself always reads the
        # innermost/current frame, the last one pushed.
        node = WorkflowNode.objects.create(
            workflow=self.workflow, node_type=WorkflowNode.NodeType.JSON_EXTRACTION, label="Extract",
            config={"extract_attribute": {"key": "name"}},
        )
        loop_stack = [
            {"node_label": "Outer", "index": 0, "item": {"name": "outer-item"}},
            {"node_label": "Inner", "index": 1, "item": {"name": "inner-item"}},
        ]
        result = json_extraction_node(self.state(loop_stack=loop_stack), node)
        self.assertEqual(result["node_outputs"]["Extract"]["value"], "inner-item")
