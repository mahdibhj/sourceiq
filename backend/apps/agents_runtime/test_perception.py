"""Tests for perception (AUTONOMOUS_AGENT.md)."""

from unittest.mock import patch

from django.test import TestCase

from apps.agents_workspace.tests import make_datasource, make_project
from apps.catalog.models import DsColumn, DsTable
from apps.llm.client import LLMError

from .perception import relevant_catalog_context, summarize_catalog


class PerceptionTestsBase(TestCase):
    def setUp(self):
        _, self.user, self.project = make_project("perception")
        self.datasource = make_datasource(self.project, self.user)
        self.orders = DsTable.objects.create(
            datasource=self.datasource, schema_name="sales", table_name="orders", description="Customer orders"
        )
        DsColumn.objects.create(ds_table=self.orders, name="id", data_type="int", ordinal_position=1, is_primary_key=True)
        DsColumn.objects.create(ds_table=self.orders, name="amount", data_type="decimal", ordinal_position=2)
        self.gl = DsTable.objects.create(datasource=self.datasource, schema_name="finance", table_name="gl")
        DsColumn.objects.create(ds_table=self.gl, name="account", data_type="varchar", ordinal_position=1)


class SummarizeCatalogTests(PerceptionTestsBase):
    def test_compact_summary_lists_tables_and_key_columns(self):
        summary = summarize_catalog(self.datasource)
        self.assertIn("sales.orders(id:int*, amount:decimal)", summary)
        self.assertIn("finance.gl(account:varchar)", summary)
        self.assertIn("Customer orders", summary)

    def test_only_tables_narrows_the_summary(self):
        summary = summarize_catalog(self.datasource, only_tables={"sales.orders"})
        self.assertIn("sales.orders", summary)
        self.assertNotIn("finance.gl", summary)


class RelevantCatalogContextTests(PerceptionTestsBase):
    @patch("apps.agents_runtime.perception.generate_structured")
    def test_narrows_to_the_llm_selected_tables(self, mock_generate):
        mock_generate.return_value = {"relevant_tables": ["sales.orders"]}
        context = relevant_catalog_context(self.datasource, "How much revenue?")
        self.assertIn("sales.orders", context)
        self.assertNotIn("finance.gl", context)

    @patch("apps.agents_runtime.perception.generate_structured")
    def test_empty_objective_skips_the_llm_and_returns_full_summary(self, mock_generate):
        context = relevant_catalog_context(self.datasource, "")
        mock_generate.assert_not_called()
        self.assertIn("sales.orders", context)
        self.assertIn("finance.gl", context)

    @patch("apps.agents_runtime.perception.generate_structured")
    def test_llm_failure_falls_back_to_full_summary(self, mock_generate):
        mock_generate.side_effect = LLMError("no provider")
        context = relevant_catalog_context(self.datasource, "anything")
        self.assertIn("sales.orders", context)
        self.assertIn("finance.gl", context)

    @patch("apps.agents_runtime.perception.generate_structured")
    def test_unusable_answer_falls_back_to_full_summary(self, mock_generate):
        mock_generate.return_value = {"relevant_tables": ["nonexistent.table"]}
        context = relevant_catalog_context(self.datasource, "anything")
        # Narrowing to a table that doesn't exist yields nothing → fall back.
        self.assertIn("sales.orders", context)
        self.assertIn("finance.gl", context)
