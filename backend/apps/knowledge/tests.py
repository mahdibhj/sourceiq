from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .analyst import analyze_document
from .context import insights_block, select_insights
from .fetching import FetchFailed, validate_url
from .ingestion import compute_hash, content_type_for_filename
from .models import DocInsight, DocSection, DsDocument, UsageTag
from .resolution import CatalogIndex
from .sectioning import MAX_CHARS, split_into_sections


def make_project(prefix="know"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


def make_datasource(project, owner, name="ds"):
    return DataSource.objects.create(
        project=project,
        db_type=DBType.objects.get(code="postgresql"),
        name=name,
        host="x",
        port=5432,
        database_name="x",
        username="x",
        password_encrypted="x",
        created_by=owner,
    )


# --- Deterministic: sectioning ------------------------------------------------


class SectioningTests(SimpleTestCase):
    def test_headings_start_new_sections(self):
        text = "# Invoices\nInvoices are stored in OINV.\n\n# Customers\nCustomers live in OCRD."
        sections = split_into_sections(text)
        self.assertEqual([s["heading"] for s in sections], ["Invoices", "Customers"])
        self.assertIn("OINV", sections[0]["text"])
        self.assertIn("OCRD", sections[1]["text"])

    def test_small_table_is_never_split(self):
        table = "\n".join(["| col | desc |", "| --- | --- |"] + [f"| row{i} | d{i} |" for i in range(10)])
        sections = split_into_sections(f"# Dictionary\n\n{table}")
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]["text"].count("| row"), 10)

    def test_oversized_table_is_split_with_header_repeated(self):
        rows = [f"| column_{i} | a fairly long description of column number {i} |" for i in range(400)]
        table = "\n".join(["| name | description |", "| --- | --- |"] + rows)
        sections = split_into_sections(table)

        self.assertGreater(len(sections), 1)
        for section in sections:
            self.assertTrue(section["text"].startswith("| name | description |"))
            self.assertLessEqual(section["char_count"], MAX_CHARS + 200)

    def test_pdf_page_markers_become_page_refs(self):
        text = "<!-- page 1 -->\nFirst page content.\n\n<!-- page 7 -->\nSeventh page content."
        sections = split_into_sections(text)
        refs = {s["page_ref"] for s in sections}
        self.assertIn("p. 1", refs)
        self.assertIn("p. 7", refs)

    def test_orders_are_sequential_from_zero(self):
        text = "\n\n".join(f"# H{i}\nbody {i}" for i in range(5))
        sections = split_into_sections(text)
        self.assertEqual([s["order"] for s in sections], [0, 1, 2, 3, 4])


class HtmlExtractionTests(SimpleTestCase):
    def test_headings_tables_and_chrome_handling(self):
        from .parsers import extract_html

        html = """
        <html><head><title>Wiki</title></head><body>
          <nav>Home | Search</nav>
          <main>
            <h1>Invoices</h1>
            <p>The OINV table holds invoice headers.</p>
            <table><tr><th>Column</th><th>Meaning</th></tr>
                   <tr><td>DocTotal</td><td>Invoice total</td></tr></table>
          </main>
          <script>var tracking = 1;</script>
          <footer>Copyright</footer>
        </body></html>
        """
        text = extract_html(html)
        self.assertIn("# Invoices", text)
        self.assertIn("| Column | Meaning |", text)
        self.assertIn("| DocTotal | Invoice total |", text)
        # Navigation, scripts and footers are chrome, not documentation.
        self.assertNotIn("tracking", text)
        self.assertNotIn("Copyright", text)
        self.assertNotIn("Home | Search", text)

    def test_javascript_rendered_page_fails_with_an_actionable_reason(self):
        from .parsers import ExtractionFailed, extract_html

        with self.assertRaises(ExtractionFailed) as ctx:
            extract_html("<html><body><div id='root'></div><script>render()</script></body></html>")
        self.assertIn("JavaScript", str(ctx.exception))

    def test_title_is_read_from_the_page(self):
        from .parsers import html_title

        self.assertEqual(html_title("<html><head><title> Data model </title></head></html>"), "Data model")


class ContentTypeTests(SimpleTestCase):
    def test_known_extensions_resolve(self):
        self.assertEqual(content_type_for_filename("dict.xlsx"), DsDocument.ContentType.EXCEL)
        self.assertEqual(content_type_for_filename("spec.PDF"), DsDocument.ContentType.PDF)
        self.assertEqual(content_type_for_filename("erd.png"), DsDocument.ContentType.IMAGE)

    def test_unknown_extension_is_refused(self):
        self.assertIsNone(content_type_for_filename("archive.zip"))
        self.assertIsNone(content_type_for_filename("noextension"))

    def test_hash_is_stable_and_content_sensitive(self):
        self.assertEqual(compute_hash("abc"), compute_hash("abc"))
        self.assertNotEqual(compute_hash("abc"), compute_hash("abd"))


# --- Deterministic: URL guardrails --------------------------------------------


class UrlGuardrailTests(SimpleTestCase):
    def test_non_http_scheme_refused(self):
        for url in ("file:///etc/passwd", "ftp://example.com/x", "gopher://example.com"):
            with self.assertRaises(FetchFailed):
                validate_url(url)

    def test_loopback_refused(self):
        with patch("apps.knowledge.fetching.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 80))]):
            with self.assertRaises(FetchFailed) as ctx:
                validate_url("http://localhost/doc")
        self.assertIn("private or reserved", str(ctx.exception))

    def test_private_range_refused(self):
        with patch("apps.knowledge.fetching.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 80))]):
            with self.assertRaises(FetchFailed):
                validate_url("http://internal.example.com/doc")

    def test_cloud_metadata_address_refused(self):
        with patch(
            "apps.knowledge.fetching.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 80))]
        ):
            with self.assertRaises(FetchFailed):
                validate_url("http://metadata.example.com/")

    def test_any_private_record_refuses_the_whole_host(self):
        # A host answering with both a public and a private address must be
        # refused — otherwise which one gets used is a coin flip.
        with patch(
            "apps.knowledge.fetching.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 80)), (2, 1, 6, "", ("192.168.1.9", 80))],
        ):
            with self.assertRaises(FetchFailed):
                validate_url("http://mixed.example.com/")

    def test_public_address_allowed(self):
        with patch("apps.knowledge.fetching.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 80))]):
            self.assertEqual(validate_url("https://example.com/doc").hostname, "example.com")


# --- Deterministic: identifier resolution -------------------------------------


class ResolutionTests(TestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("resolve")
        self.datasource = make_datasource(self.project, self.owner)
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.total = DsColumn.objects.create(
            ds_table=self.orders, name="total_amount", data_type="numeric", ordinal_position=1
        )

    def test_exact_and_case_insensitive_table(self):
        index = CatalogIndex(self.datasource)
        self.assertEqual(index.resolve("orders")[0], self.orders)
        self.assertEqual(index.resolve("ORDERS")[0], self.orders)
        self.assertEqual(index.resolve("public.orders")[0], self.orders)

    def test_column_resolution(self):
        index = CatalogIndex(self.datasource)
        table, column = index.resolve("orders.total_amount")
        self.assertEqual(table, self.orders)
        self.assertEqual(column, self.total)

    def test_unknown_name_is_unresolved_not_guessed(self):
        index = CatalogIndex(self.datasource)
        self.assertEqual(index.resolve("invoices"), (None, None))
        self.assertEqual(index.resolve("orders.nonexistent_column"), (None, None))

    def test_uppercase_schema_and_table_names_resolve(self):
        # Regression: a real SAP B1 catalog is `dbo.OINV`, not `public.orders`.
        # Indexing the column key without lowercasing the schema/table parts
        # made every column-level target unresolvable (and silently capped its
        # confidence), while table-level targets kept working — so the bug only
        # showed up end-to-end.
        table = DsTable.objects.create(datasource=self.datasource, schema_name="dbo", table_name="OINV")
        column = DsColumn.objects.create(ds_table=table, name="CANCELED", data_type="char", ordinal_position=1)
        index = CatalogIndex(self.datasource)

        self.assertEqual(index.resolve("dbo.OINV.CANCELED"), (table, column))
        self.assertEqual(index.resolve("OINV.CANCELED"), (table, column))
        self.assertEqual(index.resolve("dbo.oinv.canceled"), (table, column))
        self.assertEqual(index.resolve("dbo.OINV")[0], table)

    def test_ambiguous_table_name_is_refused(self):
        DsTable.objects.create(datasource=self.datasource, schema_name="sales", table_name="orders")
        index = CatalogIndex(self.datasource)
        # Bare "orders" now matches two schemas — refused rather than picked.
        self.assertEqual(index.resolve("orders"), (None, None))
        # Fully qualified still resolves.
        self.assertEqual(index.resolve("public.orders")[0], self.orders)


# --- The agent's guardrails ---------------------------------------------------


class AnalystGuardrailTests(TestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("analyst")
        self.datasource = make_datasource(self.project, self.owner)
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.document = DsDocument.objects.create(
            datasource=self.datasource,
            title="Spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
            extracted_text="Cancelled orders carry status C and must be excluded from revenue.",
        )
        self.section = DocSection.objects.create(
            document=self.document,
            order=0,
            text="Cancelled orders carry status C and must be excluded from revenue.",
            char_count=66,
        )

    def _run(self, insights, summary=True):
        responses = [{"sections": [{"section_id": self.section.id, "usage_tags": ["sql_dev"]}], "insights": insights}]
        if summary:
            responses.append({"summary": "A spec.", "language": "en"})
        with patch("apps.knowledge.analyst.generate_structured", side_effect=responses):
            analyze_document(self.document)
        self.document.refresh_from_db()

    def test_valid_insight_is_stored_and_resolved(self):
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "business_rule",
                    "statement": "Exclude cancelled orders from revenue.",
                    "evidence": "Cancelled orders carry status C",
                    "usage_tags": ["sql_dev"],
                    "target": "orders",
                    "confidence": 0.9,
                }
            ]
        )
        insight = DocInsight.objects.get()
        self.assertEqual(insight.ds_table, self.orders)
        self.assertEqual(insight.status, DocInsight.Status.DRAFT)
        self.assertAlmostEqual(insight.confidence, 0.9)
        self.assertEqual(self.document.analysis_status, DsDocument.AnalysisStatus.ANALYZED)

    def test_fabricated_quote_is_dropped(self):
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "business_rule",
                    "statement": "Orders are archived after 5 years.",
                    "evidence": "Orders are archived after five years, per policy.",
                    "usage_tags": ["sql_dev"],
                    "target": "orders",
                    "confidence": 0.95,
                }
            ]
        )
        self.assertEqual(DocInsight.objects.count(), 0)

    def test_quote_matching_ignores_whitespace_reflow(self):
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "business_rule",
                    "statement": "Exclude cancelled orders.",
                    "evidence": "Cancelled orders\n  carry   status C",
                    "usage_tags": [],
                    "target": "",
                    "confidence": 0.8,
                }
            ]
        )
        self.assertEqual(DocInsight.objects.count(), 1)

    def test_hallucinated_target_gets_no_fk_and_capped_confidence(self):
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "business_rule",
                    "statement": "Something about invoices.",
                    "evidence": "must be excluded from revenue",
                    "usage_tags": ["sql_dev"],
                    "target": "INVOICES_HEADER",
                    "confidence": 0.99,
                }
            ]
        )
        insight = DocInsight.objects.get()
        self.assertIsNone(insight.ds_table)
        self.assertIsNone(insight.ds_column)
        self.assertEqual(insight.proposed_target, "INVOICES_HEADER")
        self.assertLessEqual(insight.confidence, 0.5)

    def test_echoed_section_label_still_resolves(self):
        # Regression, found end-to-end against gpt-5: the model answered
        # `section_id: "SECTION 5 — 4. OFAC — Historique…"` instead of the
        # integer, and the insight was dropped silently — the exact failure
        # mode this module refuses everywhere else.
        self._run(
            [
                {
                    "section_id": f"SECTION {self.section.id} — Cancelled orders",
                    "kind": "business_rule",
                    "statement": "Exclude cancelled orders.",
                    "evidence": "must be excluded from revenue",
                    "usage_tags": ["sql_dev"],
                    "target": "orders",
                    "confidence": 0.9,
                }
            ]
        )
        self.assertEqual(DocInsight.objects.count(), 1)
        self.assertEqual(DocInsight.objects.get().section, self.section)

    def test_unusable_section_id_falls_back_only_when_unambiguous(self):
        # One section in the batch: no ambiguity about where it came from.
        self._run(
            [
                {
                    "section_id": None,
                    "kind": "business_rule",
                    "statement": "A rule.",
                    "evidence": "status C",
                    "usage_tags": [],
                    "target": "",
                    "confidence": 0.7,
                }
            ]
        )
        self.assertEqual(DocInsight.objects.count(), 1)

    def test_invalid_kind_and_tags_are_normalized(self):
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "totally_made_up_kind",
                    "statement": "A statement.",
                    "evidence": "status C",
                    "usage_tags": ["sql_dev", "not_a_real_tag"],
                    "target": "",
                    "confidence": 0.5,
                }
            ]
        )
        insight = DocInsight.objects.get()
        self.assertEqual(insight.kind, DocInsight.Kind.OTHER)
        self.assertEqual(insight.usage_tags, ["sql_dev"])

    def test_agent_never_writes_to_the_catalog(self):
        before = (self.orders.description, self.orders.ai_description, self.orders.grain)
        self._run(
            [
                {
                    "section_id": self.section.id,
                    "kind": "grain",
                    "statement": "One row per order.",
                    "evidence": "Cancelled orders",
                    "usage_tags": ["catalog_doc"],
                    "target": "orders",
                    "confidence": 0.9,
                }
            ]
        )
        self.orders.refresh_from_db()
        self.assertEqual((self.orders.description, self.orders.ai_description, self.orders.grain), before)

    def test_reanalysis_keeps_human_decisions_and_clears_drafts(self):
        accepted = DocInsight.objects.create(
            document=self.document,
            section=self.section,
            kind=DocInsight.Kind.BUSINESS_RULE,
            statement="A human accepted this.",
            evidence="status C",
            status=DocInsight.Status.ACCEPTED,
        )
        DocInsight.objects.create(
            document=self.document,
            section=self.section,
            kind=DocInsight.Kind.OTHER,
            statement="An unreviewed draft.",
            evidence="status C",
            status=DocInsight.Status.DRAFT,
        )
        self._run([])
        remaining = list(DocInsight.objects.values_list("id", flat=True))
        self.assertEqual(remaining, [accepted.id])

    def test_failure_leaves_a_terminal_state_with_a_reason(self):
        with patch("apps.knowledge.analyst.generate_structured", side_effect=RuntimeError("provider exploded")):
            analyze_document(self.document)
        self.document.refresh_from_db()
        self.assertEqual(self.document.analysis_status, DsDocument.AnalysisStatus.FAILED)
        self.assertIn("provider exploded", self.document.analysis_error)


# --- Injection into agent prompts ---------------------------------------------


class InsightsBlockTests(TestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("inject")
        self.datasource = make_datasource(self.project, self.owner)
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.other = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="products")
        self.document = DsDocument.objects.create(
            datasource=self.datasource,
            title="Spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
        )

    def _insight(self, **kwargs):
        defaults = {
            "document": self.document,
            "kind": DocInsight.Kind.BUSINESS_RULE,
            "statement": "A rule.",
            "evidence": "quote",
            "usage_tags": [UsageTag.SQL_DEV],
            "confidence": 0.8,
            "status": DocInsight.Status.DRAFT,
        }
        defaults.update(kwargs)
        return DocInsight.objects.create(**defaults)

    def test_no_documentation_produces_an_empty_block(self):
        # The non-regression invariant: agents' prompts are unchanged on a
        # datasource nobody has uploaded anything to.
        self.assertEqual(insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV), "")

    def test_relevant_insight_is_included_with_provenance(self):
        self._insight(ds_table=self.orders, statement="Exclude cancelled orders.")
        block = insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertIn("Exclude cancelled orders.", block)
        self.assertIn("Spec", block)
        self.assertIn("UNVERIFIED", block)

    def test_accepted_insight_is_labelled_validated_and_ranked_first(self):
        self._insight(ds_table=self.orders, statement="Draft rule.", confidence=0.99)
        self._insight(ds_table=self.orders, statement="Reviewed rule.", status=DocInsight.Status.ACCEPTED, confidence=0.1)
        block = insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertLess(block.index("Reviewed rule."), block.index("Draft rule."))
        self.assertIn("validated", block)

    def test_other_tables_insights_are_not_pulled_in(self):
        self._insight(ds_table=self.other, statement="About products only.")
        block = insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertEqual(block, "")

    def test_datasource_wide_insight_applies_to_any_table(self):
        self._insight(statement="All amounts exclude tax.")
        block = insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertIn("All amounts exclude tax.", block)

    def test_unresolved_target_is_not_treated_as_a_datasource_wide_fact(self):
        # Found end-to-end: an insight about a table absent from the catalog
        # has null FKs, and was therefore injected into *every* table's prompt
        # as though it were a general fact. It isn't — it's about something
        # specific we couldn't find.
        self._insight(statement="OFAC stores negotiated discounts.", proposed_target="OFAC")
        self.assertEqual(
            insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders]), ""
        )

    def test_genuinely_general_insight_still_applies_everywhere(self):
        self._insight(statement="All amounts are stored excluding tax.", proposed_target="")
        block = insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertIn("All amounts are stored excluding tax.", block)

    def test_wrong_usage_tag_is_excluded(self):
        self._insight(ds_table=self.orders, usage_tags=[UsageTag.KPI])
        self.assertEqual(
            insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders]), ""
        )

    def test_rejected_insight_never_reaches_a_prompt(self):
        self._insight(ds_table=self.orders, status=DocInsight.Status.REJECTED, statement="Rejected rule.")
        self.assertEqual(
            insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders]), ""
        )

    def test_strict_mode_excludes_unreviewed_insights(self):
        self._insight(ds_table=self.orders, statement="Draft rule.")
        self.datasource.use_unreviewed_insights = False
        self.datasource.save(update_fields=["use_unreviewed_insights"])
        self.assertEqual(
            insights_block(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders]), ""
        )

    def test_character_budget_is_enforced(self):
        for i in range(30):
            self._insight(ds_table=self.orders, statement=f"Rule number {i}: " + "x" * 200)
        block = insights_block(
            datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders], max_chars=600
        )
        self.assertLessEqual(len(block), 600 + len(block.split("\n")[0]) + 100)

    def test_item_cap_is_enforced(self):
        for i in range(30):
            self._insight(ds_table=self.orders, statement=f"Distinct rule {i}.")
        selected = select_insights(
            datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders], max_items=5
        )
        self.assertEqual(len(selected), 5)

    def test_duplicate_statements_are_deduplicated(self):
        other_document = DsDocument.objects.create(
            datasource=self.datasource,
            title="Second spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
        )
        self._insight(ds_table=self.orders, statement="Exclude cancelled orders.")
        self._insight(document=other_document, ds_table=self.orders, statement="Exclude  Cancelled orders.")
        selected = select_insights(datasource=self.datasource, usage_tag=UsageTag.SQL_DEV, tables=[self.orders])
        self.assertEqual(len(selected), 1)

    def test_project_scope_respects_per_datasource_strict_mode(self):
        strict = make_datasource(self.project, self.owner, name="strict-ds")
        strict.use_unreviewed_insights = False
        strict.save(update_fields=["use_unreviewed_insights"])
        strict_document = DsDocument.objects.create(
            datasource=strict,
            title="Strict spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
        )
        self._insight(statement="Permissive datasource draft.")
        self._insight(document=strict_document, statement="Strict datasource draft.")

        block = insights_block(project=self.project, usage_tag=UsageTag.SQL_DEV)
        self.assertIn("Permissive datasource draft.", block)
        self.assertNotIn("Strict datasource draft.", block)

    def test_scope_argument_is_required_and_exclusive(self):
        with self.assertRaises(ValueError):
            select_insights()
        with self.assertRaises(ValueError):
            select_insights(datasource=self.datasource, project=self.project)


class NarratorInjectionTests(TestCase):
    """The end of the wire: what the Schema Narrator's prompt actually contains."""

    def setUp(self):
        _, self.owner, self.project = make_project("narrate")
        self.datasource = make_datasource(self.project, self.owner)
        self.orders = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        DsColumn.objects.create(ds_table=self.orders, name="id", data_type="int", ordinal_position=1)

    def _narrate_prompt(self):
        from apps.catalog.narration import narrate_table

        with patch("apps.catalog.narration.generate_structured") as mock:
            mock.return_value = {
                "description": "d",
                "grain": "g",
                "business_entity": "b",
                "table_role": "transaction",
                "freshness": "daily",
            }
            narrate_table(self.orders)
        return mock.call_args.kwargs["prompt"]

    def test_prompt_unchanged_without_documentation(self):
        self.assertNotIn("Documentation provided by the client", self._narrate_prompt())

    def test_documented_insight_reaches_the_prompt(self):
        document = DsDocument.objects.create(
            datasource=self.datasource,
            title="Data dictionary",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
        )
        DocInsight.objects.create(
            document=document,
            ds_table=self.orders,
            kind=DocInsight.Kind.GRAIN,
            statement="One row per order line, not per order.",
            evidence="q",
            usage_tags=[UsageTag.CATALOG_DOC],
            confidence=0.9,
        )
        prompt = self._narrate_prompt()
        self.assertIn("One row per order line, not per order.", prompt)
        self.assertIn("the structural facts win", prompt)


# --- Vision -------------------------------------------------------------------


class VisionPayloadTests(TestCase):
    def setUp(self):
        from apps.llm.models import LLMProviderConfig

        _, self.owner, self.project = make_project("vision")
        self.config = LLMProviderConfig.objects.create(
            project=self.project,
            provider=LLMProviderConfig.Provider.CLAUDE,
            api_key_encrypted="key",
            is_active=True,
        )

    def _claude_response(self):
        response = MagicMock()
        block = MagicMock()
        block.type = "text"
        block.text = '{"ok": true}'
        response.content = [block]
        response.usage.input_tokens = 1
        response.usage.output_tokens = 1
        return response

    def test_claude_receives_image_blocks(self):
        from apps.llm.client import generate_structured

        with patch("anthropic.Anthropic") as anthropic_cls:
            anthropic_cls.return_value.messages.create.return_value = self._claude_response()
            generate_structured(
                project=self.project,
                task_name="t",
                prompt="describe",
                images=[{"media_type": "image/png", "data": "QUJD"}],
            )
            content = anthropic_cls.return_value.messages.create.call_args.kwargs["messages"][0]["content"]

        self.assertEqual(content[0]["type"], "image")
        self.assertEqual(content[0]["source"]["media_type"], "image/png")
        self.assertEqual(content[-1]["type"], "text")

    def test_openai_receives_data_url(self):
        from apps.llm.client import generate_structured
        from apps.llm.models import LLMProviderConfig

        self.config.provider = LLMProviderConfig.Provider.CHATGPT
        self.config.save(update_fields=["provider"])

        response = MagicMock()
        response.choices[0].message.content = '{"ok": true}'
        response.usage.prompt_tokens = 1
        response.usage.completion_tokens = 1

        with patch("openai.OpenAI") as openai_cls:
            openai_cls.return_value.chat.completions.create.return_value = response
            generate_structured(
                project=self.project,
                task_name="t",
                prompt="describe json",
                images=[{"media_type": "image/png", "data": "QUJD"}],
            )
            content = openai_cls.return_value.chat.completions.create.call_args.kwargs["messages"][0]["content"]

        self.assertEqual(content[0]["type"], "image_url")
        self.assertTrue(content[0]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_text_only_call_still_sends_a_plain_string(self):
        from apps.llm.client import generate_structured

        with patch("anthropic.Anthropic") as anthropic_cls:
            anthropic_cls.return_value.messages.create.return_value = self._claude_response()
            generate_structured(project=self.project, task_name="t", prompt="hello")
            content = anthropic_cls.return_value.messages.create.call_args.kwargs["messages"][0]["content"]

        self.assertEqual(content, "hello")

    def test_unsupported_image_type_is_refused_before_the_call(self):
        from apps.llm.client import LLMError, generate_structured

        with self.assertRaises(LLMError):
            generate_structured(
                project=self.project,
                task_name="t",
                prompt="x",
                images=[{"media_type": "image/tiff", "data": "QUJD"}],
            )

    def test_base64_payload_is_not_written_to_the_log(self):
        from apps.llm.client import generate_structured
        from apps.llm.models import LLMCallLog

        with patch("anthropic.Anthropic") as anthropic_cls:
            anthropic_cls.return_value.messages.create.return_value = self._claude_response()
            generate_structured(
                project=self.project,
                task_name="t",
                prompt="describe",
                images=[{"media_type": "image/png", "data": "A" * 5000}],
            )

        log = LLMCallLog.objects.get()
        self.assertNotIn("A" * 100, log.prompt)
        self.assertIn("1 image(s) attached", log.prompt)


# --- API ----------------------------------------------------------------------


class DocumentApiTests(APITestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("api")
        self.datasource = make_datasource(self.project, self.owner)
        self.client.force_authenticate(self.owner)

    @patch("apps.knowledge.views.ingest_document_task.delay")
    def test_upload_queues_ingestion(self, mock_delay):
        upload = SimpleUploadedFile("dictionary.md", b"# Title\n\nSome content.", content_type="text/markdown")
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/documents/", {"file": upload}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(DsDocument.objects.count(), 1)
        mock_delay.assert_called_once()

    def test_unsupported_file_type_is_refused_at_upload(self):
        upload = SimpleUploadedFile("payload.zip", b"PK\x03\x04", content_type="application/zip")
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/documents/", {"file": upload}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "unsupported_file_type")
        self.assertEqual(DsDocument.objects.count(), 0)

    def test_private_url_is_refused_synchronously(self):
        with patch("apps.knowledge.fetching.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.1.2.3", 80))]):
            response = self.client.post(
                f"/api/v1/datasources/{self.datasource.id}/documents/from-url/",
                {"url": "http://intranet.example.com/wiki"},
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "invalid_url")
        self.assertEqual(DsDocument.objects.count(), 0)

    @patch("apps.knowledge.views.ingest_document_task.delay")
    def test_pasted_text_creates_a_document(self, mock_delay):
        response = self.client.post(
            f"/api/v1/datasources/{self.datasource.id}/documents/from-text/",
            {"title": "Notes", "text": "OINV holds invoices."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(DsDocument.objects.get().extracted_text, "OINV holds invoices.")

    def test_non_member_cannot_see_documents(self):
        outsider = User.objects.create_user(username="outsider", email="o@example.com", password="pw123456789")
        self.client.force_authenticate(outsider)
        response = self.client.get(f"/api/v1/datasources/{self.datasource.id}/documents/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class InsightReviewApiTests(APITestCase):
    def setUp(self):
        _, self.owner, self.project = make_project("review")
        self.datasource = make_datasource(self.project, self.owner)
        self.table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.document = DsDocument.objects.create(
            datasource=self.datasource,
            title="Spec",
            source_kind=DsDocument.SourceKind.PASTED_TEXT,
            content_type=DsDocument.ContentType.MARKDOWN,
        )
        self.insight = DocInsight.objects.create(
            document=self.document,
            ds_table=self.table,
            kind=DocInsight.Kind.BUSINESS_RULE,
            statement="A rule.",
            evidence="verbatim quote",
            usage_tags=[UsageTag.SQL_DEV],
        )
        self.client.force_authenticate(self.owner)

    def test_accepting_records_the_reviewer(self):
        response = self.client.patch(
            f"/api/v1/doc-insights/{self.insight.id}/", {"status": "accepted"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, DocInsight.Status.ACCEPTED)
        self.assertEqual(self.insight.reviewed_by, self.owner)
        self.assertIsNotNone(self.insight.reviewed_at)

    def test_evidence_cannot_be_rewritten(self):
        self.client.patch(
            f"/api/v1/doc-insights/{self.insight.id}/", {"evidence": "something else"}, format="json"
        )
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.evidence, "verbatim quote")

    def test_statement_can_be_edited(self):
        self.client.patch(
            f"/api/v1/doc-insights/{self.insight.id}/", {"statement": "A clearer rule."}, format="json"
        )
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.statement, "A clearer rule.")

    def test_table_insights_endpoint_excludes_rejected(self):
        DocInsight.objects.create(
            document=self.document,
            ds_table=self.table,
            kind=DocInsight.Kind.OTHER,
            statement="Rejected one.",
            evidence="q",
            status=DocInsight.Status.REJECTED,
        )
        response = self.client.get(f"/api/v1/tables/{self.table.id}/doc-insights/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([i["statement"] for i in response.data], ["A rule."])
