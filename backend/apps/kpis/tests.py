import io
from unittest.mock import MagicMock, patch

import docx
import openpyxl
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from . import lineage_mapper
from .extraction import extract_document_text
from .kpi_extractor import extract_kpis
from .lineage_mapper import suggest_lineage
from .models import DocResource, KpiDomain, KpiMetricLineage, ProjectKpi


def make_project(prefix="acme"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


def make_docx_bytes():
    document = docx.Document()
    document.add_heading("Q3 KPI Definitions", level=1)
    document.add_paragraph("This document defines the KPIs tracked by Finance this quarter.")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "KPI"
    table.rows[0].cells[1].text = "Formula"
    row = table.add_row()
    row.cells[0].text = "Gross Margin %"
    row.cells[1].text = "Revenue minus COGS, divided by Revenue"
    buf = io.BytesIO()
    document.save(buf)
    buf.seek(0)
    return buf.read()


def make_xlsx_bytes():
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "KPIs"
    sheet.append(["KPI", "Formula"])
    sheet.append(["Average Deal Size", "Total deal value divided by number of deals"])
    buf = io.BytesIO()
    workbook.save(buf)
    buf.seek(0)
    return buf.read()


class DocumentExtractionTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("extract")

    def _make_doc(self, file_type, content, filename):
        return DocResource.objects.create(
            project=self.project,
            title=filename,
            file=SimpleUploadedFile(filename, content),
            file_type=file_type,
            uploaded_by=self.owner,
        )

    def test_word_extraction_preserves_headings_and_tables_as_markdown(self):
        doc = self._make_doc(DocResource.FileType.WORD, make_docx_bytes(), "kpis.docx")
        extract_document_text(doc)
        doc.refresh_from_db()
        self.assertEqual(doc.extraction_status, DocResource.ExtractionStatus.DONE)
        self.assertIn("# Q3 KPI Definitions", doc.extracted_text)
        self.assertIn("| KPI | Formula |", doc.extracted_text)
        self.assertIn("Gross Margin %", doc.extracted_text)

    def test_excel_extraction_serializes_rows_as_markdown_table(self):
        doc = self._make_doc(DocResource.FileType.EXCEL, make_xlsx_bytes(), "kpis.xlsx")
        extract_document_text(doc)
        doc.refresh_from_db()
        self.assertEqual(doc.extraction_status, DocResource.ExtractionStatus.DONE)
        self.assertIn("| KPI | Formula |", doc.extracted_text)
        self.assertIn("Average Deal Size", doc.extracted_text)

    def test_scanned_pdf_fails_loudly_instead_of_silently_empty(self):
        doc = self._make_doc(DocResource.FileType.PDF, b"%PDF-1.4 fake", "scan.pdf")

        fake_page = MagicMock()
        fake_page.extract_text.return_value = ""
        fake_page.extract_tables.return_value = []
        fake_pdf = MagicMock()
        fake_pdf.pages = [fake_page]
        fake_pdf.__enter__ = MagicMock(return_value=fake_pdf)
        fake_pdf.__exit__ = MagicMock(return_value=False)

        # Parsing moved to apps.knowledge.parsers (shared with datasource
        # documentation, DATASOURCE_KNOWLEDGE.md) — patch it where it lives.
        with patch("apps.knowledge.parsers.pdfplumber.open", return_value=fake_pdf):
            extract_document_text(doc)

        doc.refresh_from_db()
        self.assertEqual(doc.extraction_status, DocResource.ExtractionStatus.FAILED)
        self.assertIn("scanned/image-based", doc.extraction_error)

    def test_extraction_never_leaves_status_stuck_pending_on_unexpected_error(self):
        doc = self._make_doc(DocResource.FileType.WORD, b"not a real docx", "broken.docx")
        extract_document_text(doc)
        doc.refresh_from_db()
        self.assertEqual(doc.extraction_status, DocResource.ExtractionStatus.FAILED)
        self.assertTrue(doc.extraction_error)


class ProjectKpiModelTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("model")
        self.domain = KpiDomain.objects.get(code="finance")

    def test_cannot_save_as_validated_without_lineage(self):
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Gross Margin %", created_by=self.owner
        )
        kpi.status = ProjectKpi.Status.VALIDATED
        with self.assertRaises(ValidationError):
            kpi.save()

    def test_can_save_as_validated_with_lineage(self):
        pg_type = DBType.objects.get(code="postgresql")
        datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        table = DsTable.objects.create(datasource=datasource, schema_name="public", table_name="orders")
        column = DsColumn.objects.create(ds_table=table, name="amount")
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Total Revenue", created_by=self.owner
        )
        KpiMetricLineage.objects.create(
            kpi=kpi, ds_column=column, role=KpiMetricLineage.Role.NUMERATOR, aggregation=KpiMetricLineage.Aggregation.SUM
        )
        kpi.status = ProjectKpi.Status.VALIDATED
        kpi.save()
        kpi.refresh_from_db()
        self.assertEqual(kpi.status, ProjectKpi.Status.VALIDATED)


class KpiExtractorTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("kex")
        self.domain = KpiDomain.objects.get(code="finance")
        self.doc = DocResource.objects.create(
            project=self.project,
            title="kpis.docx",
            file=SimpleUploadedFile("kpis.docx", b"x"),
            file_type=DocResource.FileType.WORD,
            extracted_text="Gross Margin % is Revenue minus COGS, divided by Revenue, tracked monthly.",
            extraction_status=DocResource.ExtractionStatus.DONE,
            uploaded_by=self.owner,
        )

    @patch("apps.kpis.kpi_extractor.generate_structured")
    def test_extracts_draft_kpis_grounded_in_document(self, mock_generate):
        mock_generate.return_value = {
            "kpis": [
                {
                    "name": "Gross Margin %",
                    "description": "Profitability after cost of goods.",
                    "formula": "Revenue minus COGS, divided by Revenue",
                    "granularity": "Monthly",
                    "domain": "finance",
                    "source_excerpt": "Gross Margin % is Revenue minus COGS, divided by Revenue, tracked monthly.",
                }
            ]
        }
        created = extract_kpis(self.doc, triggered_by=self.owner)
        self.assertEqual(len(created), 1)
        kpi = created[0]
        self.assertEqual(kpi.status, ProjectKpi.Status.DRAFT)
        self.assertEqual(kpi.domain, self.domain)
        self.assertEqual(kpi.doc_resource, self.doc)
        self.assertTrue(kpi.source_excerpt)
        self.assertIsNone(kpi.duplicate_of)

    @patch("apps.kpis.kpi_extractor.generate_structured")
    def test_candidate_with_invalid_domain_is_dropped_not_crashed(self, mock_generate):
        mock_generate.return_value = {
            "kpis": [
                {
                    "name": "Made Up Domain KPI",
                    "description": "x",
                    "formula": None,
                    "granularity": None,
                    "domain": "not-a-real-domain",
                    "source_excerpt": "x",
                }
            ]
        }
        created = extract_kpis(self.doc, triggered_by=self.owner)
        self.assertEqual(created, [])

    @patch("apps.kpis.kpi_extractor.generate_structured")
    def test_close_name_match_flagged_as_duplicate_not_silently_created(self, mock_generate):
        existing = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Gross Margin %", created_by=self.owner
        )
        mock_generate.return_value = {
            "kpis": [
                {
                    "name": "Gross Margin",
                    "description": "x",
                    "formula": None,
                    "granularity": None,
                    "domain": "finance",
                    "source_excerpt": "x",
                }
            ]
        }
        created = extract_kpis(self.doc, triggered_by=self.owner)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].duplicate_of, existing)

    def test_raises_if_document_not_yet_extracted(self):
        self.doc.extraction_status = DocResource.ExtractionStatus.PENDING
        self.doc.save()
        with self.assertRaises(ValueError):
            extract_kpis(self.doc)

    @patch("apps.kpis.kpi_extractor.generate_structured")
    def test_archived_kpi_is_not_flagged_as_a_duplicate_target(self, mock_generate):
        archived = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Gross Margin %", created_by=self.owner,
            is_archived=True,
        )
        mock_generate.return_value = {
            "kpis": [
                {
                    "name": "Gross Margin",
                    "description": "x",
                    "formula": None,
                    "granularity": None,
                    "domain": "finance",
                    "source_excerpt": "x",
                }
            ]
        }
        created = extract_kpis(self.doc, triggered_by=self.owner)
        self.assertEqual(len(created), 1)
        self.assertIsNone(created[0].duplicate_of)
        self.assertNotEqual(created[0].duplicate_of, archived)


class LineageMapperTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("lin")
        self.domain = KpiDomain.objects.get(code="finance")
        pg_type = DBType.objects.get(code="postgresql")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="orders",
            grain="One row per order",
            table_role=DsTable.TableRole.TRANSACTION,
        )
        self.amount_column = DsColumn.objects.create(
            ds_table=self.table, name="amount", data_type="numeric", description="Order amount in USD.",
            is_primary_key=False,
        )
        DsColumn.objects.create(ds_table=self.table, name="id", is_primary_key=True)
        self.table.save()  # recompute readiness -> ready
        self.kpi = ProjectKpi.objects.create(
            project=self.project,
            domain=self.domain,
            name="Total Revenue",
            description="Sum of all order amounts.",
            formula="Sum of order amount",
            created_by=self.owner,
        )

    @patch("apps.kpis.lineage_mapper.generate_structured")
    def test_suggests_lineage_from_documented_columns(self, mock_generate):
        mock_generate.side_effect = [
            {"tables": [{"table_id": self.table.id, "likelihood": 90}]},
            {
                "lineage": [{"column_id": self.amount_column.id, "role": "numerator", "aggregation": "sum"}],
                "insufficient_data_reason": None,
            },
        ]
        result = suggest_lineage(self.kpi)
        self.assertEqual(len(result["lineage"]), 1)
        self.assertEqual(result["lineage"][0]["ds_column"], self.amount_column.id)
        self.assertIsNone(result["insufficient_data_reason"])

    @patch("apps.kpis.lineage_mapper.generate_structured")
    def test_suggestion_referencing_nonexistent_column_is_dropped(self, mock_generate):
        mock_generate.side_effect = [
            {"tables": [{"table_id": self.table.id, "likelihood": 90}]},
            {
                "lineage": [{"column_id": 999999, "role": "numerator", "aggregation": "sum"}],
                "insufficient_data_reason": None,
            },
        ]
        result = suggest_lineage(self.kpi)
        self.assertEqual(result["lineage"], [])

    @patch("apps.kpis.lineage_mapper.generate_structured")
    def test_table_below_relevance_threshold_is_excluded_from_column_prompt(self, mock_generate):
        mock_generate.return_value = {"tables": [{"table_id": self.table.id, "likelihood": 4}]}
        result = suggest_lineage(self.kpi)
        self.assertEqual(result["lineage"], [])
        self.assertTrue(result["insufficient_data_reason"])
        mock_generate.assert_called_once()

    @patch("apps.kpis.lineage_mapper.TABLE_TOP_N", 1)
    @patch("apps.kpis.lineage_mapper.generate_structured")
    def test_relevant_tables_capped_to_top_n_even_when_more_clear_the_floor(self, mock_generate):
        # A percentage floor alone doesn't bound prompt size on a catalog where
        # many tables are all plausibly relevant — this pins the additional
        # hard cap that was added after that showed up on a real 247-table
        # project (72 tables cleared a 5% floor, still 10k+ columns).
        other_table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="line_items",
            grain="One row per order line",
            table_role=DsTable.TableRole.TRANSACTION,
        )
        DsColumn.objects.create(ds_table=other_table, name="qty", data_type="numeric", description="Quantity.")
        DsColumn.objects.create(ds_table=other_table, name="id", is_primary_key=True)
        other_table.save()  # recompute readiness -> ready

        mock_generate.return_value = {
            "tables": [
                {"table_id": self.table.id, "likelihood": 50},
                {"table_id": other_table.id, "likelihood": 90},
            ]
        }
        tables = list(lineage_mapper._ready_tables(self.kpi.project))
        relevant = lineage_mapper._filter_relevant_tables(self.kpi, tables, provider=None, triggered_by=None)
        self.assertEqual([t.id for t in relevant], [other_table.id])

    def test_no_documented_columns_returns_insufficient_data_without_calling_llm(self):
        DsColumn.objects.all().delete()
        DsTable.objects.all().delete()
        result = suggest_lineage(self.kpi)
        self.assertEqual(result["lineage"], [])
        self.assertTrue(result["insufficient_data_reason"])


class KpiApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("api")
        self.domain = KpiDomain.objects.get(code="finance")

        self.viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)

        self.architect = User.objects.create_user(
            username="architect", email="architect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)

        pg_type = DBType.objects.get(code="postgresql")
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=pg_type,
            name="ds",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.column = DsColumn.objects.create(ds_table=self.table, name="amount")

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_viewer_can_list_kpis_but_not_create(self):
        self.auth_as(self.viewer)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/kpis/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/kpis/",
            {"domain": self.domain.id, "name": "Test KPI"},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_architect_can_create_kpi_manually(self):
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/kpis/",
            {"domain": self.domain.id, "name": "Manual KPI", "description": "Entered by hand."},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], "draft")

    def test_cannot_patch_status_to_validated_without_lineage(self):
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="No Lineage KPI", created_by=self.owner
        )
        self.auth_as(self.architect)
        response = self.client.patch(f"/api/v1/kpis/{kpi.id}/", {"status": "validated"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_can_validate_after_lineage_added_via_api(self):
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Has Lineage KPI", created_by=self.owner
        )
        self.auth_as(self.architect)

        response = self.client.post(
            f"/api/v1/kpis/{kpi.id}/lineage/",
            [{"ds_column": self.column.id, "role": "numerator", "aggregation": "sum"}],
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.patch(f"/api/v1/kpis/{kpi.id}/", {"status": "validated"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "validated")

    def test_add_lineage_rejects_column_from_another_project(self):
        other_org, other_owner, other_project = make_project("other")
        pg_type = DBType.objects.get(code="postgresql")
        other_ds = DataSource.objects.create(
            project=other_project,
            db_type=pg_type,
            name="ds2",
            host="x",
            port=5432,
            database_name="x",
            username="x",
            password_encrypted="x",
            created_by=other_owner,
        )
        other_table = DsTable.objects.create(datasource=other_ds, schema_name="public", table_name="foreign")
        other_column = DsColumn.objects.create(ds_table=other_table, name="col")

        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Cross Project KPI", created_by=self.owner
        )
        self.auth_as(self.architect)
        response = self.client.post(
            f"/api/v1/kpis/{kpi.id}/lineage/",
            [{"ds_column": other_column.id, "role": "numerator", "aggregation": "sum"}],
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_lineage_delete(self):
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Delete Lineage KPI", created_by=self.owner
        )
        lineage = KpiMetricLineage.objects.create(
            kpi=kpi, ds_column=self.column, role=KpiMetricLineage.Role.NUMERATOR
        )
        self.auth_as(self.architect)
        response = self.client.delete(f"/api/v1/lineage/{lineage.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(KpiMetricLineage.objects.filter(id=lineage.id).exists())

    def test_resolve_duplicate_accept_new_clears_flag(self):
        existing = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Existing KPI", created_by=self.owner
        )
        candidate = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Existing KPI v2", duplicate_of=existing,
            created_by=self.owner,
        )
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{candidate.id}/resolve-duplicate/", {"action": "accept_new"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        candidate.refresh_from_db()
        self.assertIsNone(candidate.duplicate_of)

    def test_resolve_duplicate_discard_deletes_candidate(self):
        existing = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Existing KPI", created_by=self.owner
        )
        candidate = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Existing KPI v2", duplicate_of=existing,
            created_by=self.owner,
        )
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{candidate.id}/resolve-duplicate/", {"action": "discard"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(ProjectKpi.objects.filter(id=candidate.id).exists())
        self.assertTrue(ProjectKpi.objects.filter(id=existing.id).exists())

    @patch("apps.kpis.views.extract_document_text_task.delay")
    def test_document_upload_triggers_extraction_task(self, mock_delay):
        self.auth_as(self.architect)
        upload = SimpleUploadedFile("kpis.docx", make_docx_bytes())
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/documents/",
            {"title": "KPI doc", "file": upload},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["file_type"], "word")
        mock_delay.assert_called_once()

    @patch("apps.kpis.views.extract_kpis_task.delay")
    def test_extract_kpis_endpoint_requires_extraction_done_first(self, mock_delay):
        doc = DocResource.objects.create(
            project=self.project,
            title="pending doc",
            file=SimpleUploadedFile("pending.docx", b"x"),
            file_type=DocResource.FileType.WORD,
            uploaded_by=self.owner,
        )
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/documents/{doc.id}/extract-kpis/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_delay.assert_not_called()

    @patch("apps.kpis.views.suggest_lineage")
    def test_lineage_suggestions_endpoint(self, mock_suggest):
        mock_suggest.return_value = {
            "lineage": [{"ds_column": self.column.id, "ds_column_name": "public.orders.amount", "role": "numerator", "aggregation": "sum"}],
            "insufficient_data_reason": None,
        }
        kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Suggest KPI", created_by=self.owner
        )
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/kpis/{kpi.id}/lineage-suggestions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["lineage"]), 1)


class KpiArchiveApiTests(APITestCase):
    """KPI_PROCESSING.md — archiving hides a KPI from normal use without
    deleting it."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("archive")
        self.domain = KpiDomain.objects.get(code="finance")
        self.architect = User.objects.create_user(
            username="archarchitect", email="archarchitect@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=self.architect, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.architect, project=self.project, role=UserProjectRole.Role.ARCHITECT)
        self.viewer = User.objects.create_user(username="archviewer", email="archviewer@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.viewer, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        UserProjectRole.objects.create(user=self.viewer, project=self.project, role=UserProjectRole.Role.VIEWER)
        self.kpi = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Gross Margin", created_by=self.owner
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_archive_sets_flag_and_timestamp(self):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{self.kpi.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_archived"])
        self.assertIsNotNone(response.data["archived_at"])
        self.kpi.refresh_from_db()
        self.assertTrue(self.kpi.is_archived)
        self.assertIsNotNone(self.kpi.archived_at)

    def test_archiving_twice_is_rejected(self):
        self.kpi.is_archived = True
        self.kpi.archived_at = "2026-01-01T00:00:00Z"
        self.kpi.save()
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{self.kpi.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "already_archived")

    def test_unarchive_clears_flag_and_timestamp(self):
        self.kpi.is_archived = True
        self.kpi.archived_at = "2026-01-01T00:00:00Z"
        self.kpi.save()
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{self.kpi.id}/unarchive/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_archived"])
        self.assertIsNone(response.data["archived_at"])

    def test_unarchiving_a_non_archived_kpi_is_rejected(self):
        self.auth_as(self.architect)
        response = self.client.post(f"/api/v1/kpis/{self.kpi.id}/unarchive/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "not_archived")

    def test_default_list_excludes_archived(self):
        archived = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Archived KPI", created_by=self.owner,
            is_archived=True,
        )
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/kpis/")
        ids = [row["id"] for row in response.data]
        self.assertIn(self.kpi.id, ids)
        self.assertNotIn(archived.id, ids)

    def test_archived_query_param_returns_only_archived(self):
        archived = ProjectKpi.objects.create(
            project=self.project, domain=self.domain, name="Archived KPI", created_by=self.owner,
            is_archived=True,
        )
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/kpis/?archived=true")
        ids = [row["id"] for row in response.data]
        self.assertEqual(ids, [archived.id])

    def test_archived_kpi_is_not_retrievable(self):
        self.kpi.is_archived = True
        self.kpi.archived_at = "2026-01-01T00:00:00Z"
        self.kpi.save()
        self.auth_as(self.architect)
        response = self.client.get(f"/api/v1/kpis/{self.kpi.id}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_archived_kpi_cannot_be_edited(self):
        self.kpi.is_archived = True
        self.kpi.archived_at = "2026-01-01T00:00:00Z"
        self.kpi.save()
        self.auth_as(self.architect)
        response = self.client.patch(f"/api/v1/kpis/{self.kpi.id}/", {"name": "Renamed"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_viewer_cannot_archive(self):
        self.auth_as(self.viewer)
        response = self.client.post(f"/api/v1/kpis/{self.kpi.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class KpiDomainPermissionTests(APITestCase):
    """`KpiDomainViewSet` used to carry `permission_classes = ()` — the one
    endpoint in the API that answered an unauthenticated caller
    (docs/SECURITY_REVIEW.md C-07)."""

    def test_anonymous_caller_is_refused(self):
        response = self.client.get("/api/v1/kpi-domains/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_authenticated_caller_still_gets_the_list(self):
        user = User.objects.create_user(username="domains", email="domains@example.com", password="pw123456789")
        self.client.force_authenticate(user=user)

        response = self.client.get("/api/v1/kpi-domains/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(any(domain["code"] == "finance" for domain in response.data))
