"""Tests for the real `filter_relevant_items` / `chunk_input` executors.
Both only read `node.config`,
`node.label` and `state["node_outputs"]`, so a stand-in node keeps these off the
DB (SimpleTestCase)."""

import json
from types import SimpleNamespace

from django.test import SimpleTestCase

from .transforms import chunk_input_node, filter_relevant_items_node


def _node(config=None, label="Node"):
    return SimpleNamespace(config=config or {}, label=label)


def _state(node_outputs=None):
    return {"node_outputs": node_outputs or {}, "loop_stack": []}


class FilterRelevantItemsTests(SimpleTestCase):
    def test_filters_a_get_answer_array_by_keyword(self):
        state = _state(
            {
                "Tables": {
                    "kind": "get_answer",
                    "answer": {"tables": ["sales_orders", "customers", "sales_returns"]},
                    "error": "",
                    "response_value": None,
                }
            }
        )
        node = _node({"source": {"nodeType": "get_answer", "label": "Tables", "itemsKey": "tables"}, "keywords": ["sales"]})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["kind"], "filter_relevant_items")
        self.assertEqual(out["items"], ["sales_orders", "sales_returns"])
        self.assertEqual(json.loads(out["text"]), ["sales_orders", "sales_returns"])

    def test_no_keywords_keeps_everything(self):
        state = _state({"V": {"kind": "http_tool", "status_code": 200, "body": '["a", "b"]', "error": ""}})
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["a", "b"])

    def test_match_all_requires_every_keyword(self):
        state = _state({"V": {"kind": "http_tool", "status_code": 200, "body": '["red fox", "red car", "blue fox"]', "error": ""}})
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}, "keywords": ["red", "fox"], "match": "all"})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["red fox"])

    def test_match_any_is_the_default(self):
        state = _state({"V": {"kind": "http_tool", "status_code": 200, "body": '["red", "blue", "green"]', "error": ""}})
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}, "keywords": ["red", "green"]})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["red", "green"])

    def test_case_insensitive_by_default(self):
        state = _state({"V": {"kind": "http_tool", "status_code": 200, "body": '["SALES", "cost"]', "error": ""}})
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}, "keywords": ["sales"]})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["SALES"])

    def test_case_sensitive_when_configured(self):
        state = _state({"V": {"kind": "http_tool", "status_code": 200, "body": '["SALES", "sales"]', "error": ""}})
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}, "keywords": ["sales"], "case_sensitive": True})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["sales"])

    def test_filters_dict_items_by_nested_value(self):
        state = _state(
            {
                "V": {
                    "kind": "http_tool",
                    "status_code": 200,
                    "body": json.dumps([{"name": "orders", "domain": "sales"}, {"name": "gl", "domain": "finance"}]),
                    "error": "",
                }
            }
        )
        node = _node({"source": {"nodeType": "http_tool", "label": "V"}, "keywords": ["sales"]})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], [{"name": "orders", "domain": "sales"}])

    def test_missing_source_yields_empty_not_an_error(self):
        node = _node({"source": {"nodeType": "http_tool", "label": "Nope"}, "keywords": ["x"]})
        out = filter_relevant_items_node(_state(), node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], [])
        self.assertEqual(out["kind"], "filter_relevant_items")

    def test_unconfigured_source_yields_empty(self):
        out = filter_relevant_items_node(_state(), _node({}))["node_outputs"]["Node"]
        self.assertEqual(out["items"], [])

    def test_non_list_get_answer_value_yields_empty(self):
        state = _state({"A": {"kind": "get_answer", "answer": {"x": "not a list"}, "error": "", "response_value": None}})
        node = _node({"source": {"nodeType": "get_answer", "label": "A", "itemsKey": "x"}})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], [])

    def test_chains_off_another_filter_output(self):
        state = _state({"F1": {"kind": "filter_relevant_items", "items": ["sales_a", "sales_b", "cost_c"], "text": "[]"}})
        node = _node({"source": {"nodeType": "filter_relevant_items", "label": "F1"}, "keywords": ["cost"]})
        out = filter_relevant_items_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["items"], ["cost_c"])


class ChunkInputTests(SimpleTestCase):
    def test_splits_text_by_size(self):
        state = _state({"Doc": {"kind": "document", "attachments": [], "text": "abcdefghij"}})
        node = _node({"source": {"nodeType": "document", "label": "Doc"}, "chunk_size": 4})
        out = chunk_input_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["kind"], "chunk_input")
        self.assertEqual(out["chunks"], ["abcd", "efgh", "ij"])
        self.assertEqual(json.loads(out["text"]), ["abcd", "efgh", "ij"])

    def test_overlap_steps_back(self):
        state = _state({"Doc": {"kind": "document", "attachments": [], "text": "abcdef"}})
        node = _node({"source": {"nodeType": "document", "label": "Doc"}, "chunk_size": 4, "overlap": 2})
        out = chunk_input_node(state, node)["node_outputs"]["Node"]
        # step = 4 - 2 = 2: [0:4], [2:6], [4:6]
        self.assertEqual(out["chunks"], ["abcd", "cdef", "ef"])

    def test_overlap_at_or_above_size_is_clamped(self):
        state = _state({"Doc": {"kind": "document", "attachments": [], "text": "abcdef"}})
        node = _node({"source": {"nodeType": "document", "label": "Doc"}, "chunk_size": 3, "overlap": 10})
        out = chunk_input_node(state, node)["node_outputs"]["Node"]
        # overlap clamped to size-1=2, step=1 — always advances, never loops forever
        self.assertTrue(all(len(c) <= 3 for c in out["chunks"]))
        self.assertGreater(len(out["chunks"]), 0)

    def test_empty_text_yields_no_chunks(self):
        state = _state({"Doc": {"kind": "document", "attachments": [], "text": ""}})
        node = _node({"source": {"nodeType": "document", "label": "Doc"}, "chunk_size": 4})
        out = chunk_input_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["chunks"], [])

    def test_get_answer_source_is_json_encoded_then_chunked(self):
        state = _state({"A": {"kind": "get_answer", "answer": {"k": "v"}, "error": "", "response_value": None}})
        node = _node({"source": {"nodeType": "get_answer", "label": "A"}, "chunk_size": 1000})
        out = chunk_input_node(state, node)["node_outputs"]["Node"]
        self.assertEqual(out["chunks"], [json.dumps({"k": "v"})])

    def test_missing_source_yields_no_chunks(self):
        out = chunk_input_node(_state(), _node({"source": {"nodeType": "document", "label": "Nope"}}))["node_outputs"]["Node"]
        self.assertEqual(out["chunks"], [])

    def test_default_chunk_size_used_when_unset(self):
        state = _state({"Doc": {"kind": "document", "attachments": [], "text": "x" * 4500}})
        out = chunk_input_node(state, _node({"source": {"nodeType": "document", "label": "Doc"}}))["node_outputs"]["Node"]
        # default 2000 → ceil(4500/2000) = 3 chunks
        self.assertEqual(len(out["chunks"]), 3)
