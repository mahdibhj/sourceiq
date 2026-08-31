"""Tests for the tool registry (AUTONOMOUS_AGENT.md)."""

from django.test import SimpleTestCase

from apps.agents_studio.models import WorkflowNode

from . import tools
from .tools import TYPED_OUTPUT_KINDS, default_read_only_slugs, granted, registry

_VALID_NODE_TYPES = {choice[0] for choice in WorkflowNode.NodeType.choices}


class RegistryTests(SimpleTestCase):
    def test_registers_the_expected_plannable_tools(self):
        slugs = set(registry())
        self.assertIn("get_answer", slugs)
        self.assertIn("execute_query", slugs)
        self.assertIn("catalog_data", slugs)
        self.assertIn("http_tool", slugs)
        # The trigger and human-pause nodes are NOT plannable in N1 v1.
        self.assertNotIn("prompt", slugs)
        self.assertNotIn("ask_user", slugs)
        self.assertNotIn("for_each", slugs)

    def test_every_spec_maps_to_a_real_node_type_and_typed_output(self):
        for slug, spec in registry().items():
            self.assertEqual(spec.slug, slug)
            self.assertIn(spec.node_type, _VALID_NODE_TYPES, slug)
            self.assertIn(spec.output_kind, TYPED_OUTPUT_KINDS, slug)
            self.assertIn(spec.authority, (tools.AUTHORITY_READ, tools.AUTHORITY_WRITE), slug)

    def test_to_node_produces_a_node_type_and_dict_config(self):
        for slug, spec in registry().items():
            node_type, config = spec.to_node({})
            self.assertEqual(node_type, spec.node_type, slug)
            self.assertIsInstance(config, dict, slug)

    def test_get_answer_builds_a_manual_prompt_step(self):
        _, config = registry()["get_answer"].to_node({"prompt": "Summarize revenue."})
        self.assertEqual(config["prompt_builder"]["steps"], [{"type": "manual", "text": "Summarize revenue."}])

    def test_get_answer_empty_prompt_is_an_empty_step_list(self):
        _, config = registry()["get_answer"].to_node({})
        self.assertEqual(config["prompt_builder"]["steps"], [])

    def test_execute_query_builds_manual_query_content(self):
        _, config = registry()["execute_query"].to_node({"sql": "SELECT 1"})
        self.assertEqual(config["query_content"], {"source": "manual", "text": "SELECT 1"})

    def test_http_tool_maps_method_and_headers(self):
        _, config = registry()["http_tool"].to_node(
            {"url": "https://x", "method": "post", "headers": {"A": "1"}, "body": "b"}
        )
        self.assertEqual(config["method"], "POST")
        self.assertEqual(config["headers"], {"A": "1"})
        self.assertEqual(config["url"], "https://x")


class GrantedTests(SimpleTestCase):
    def test_narrows_to_the_whitelist(self):
        g = granted(["get_answer", "execute_query"])
        self.assertEqual(set(g), {"get_answer", "execute_query"})

    def test_ignores_unknown_slugs_never_invents(self):
        g = granted(["get_answer", "definitely_not_a_tool"])
        self.assertEqual(set(g), {"get_answer"})

    def test_empty_or_none_grants_nothing(self):
        self.assertEqual(granted([]), {})
        self.assertEqual(granted(None), {})

    def test_default_read_only_excludes_http_writes(self):
        defaults = default_read_only_slugs()
        self.assertIn("get_answer", defaults)
        self.assertIn("execute_query", defaults)
        self.assertNotIn("http_tool", defaults)
