"""Tests for Documentation Management.

Covers the schema + seeded built-in themes/templates, the API slice (list
templates/themes, create from template, list/archive/duplicate/delete
documents) and the block collectors.
"""

import json

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import BlockType, DocExport, DocSection, DocSnapshot, DocTemplate, DocTheme, Document


def make_project(prefix="doc"):
    org = Organization.objects.create(name="Acme Corp", slug=f"{prefix}-corp")
    owner = User.objects.create_user(
        username=f"{prefix}owner", email=f"{prefix}owner@example.com", password="pw123456789"
    )
    OrganizationMembership.objects.create(user=owner, organization=org, role=OrganizationMembership.Role.OWNER)
    project = Project.objects.create(organization=org, name="Warehouse", owner=owner)
    UserProjectRole.objects.create(user=owner, project=project, role=UserProjectRole.Role.OWNER)
    return org, owner, project


class SeedBuiltinsTest(TestCase):
    def test_builtin_templates_seeded(self):
        codes = set(
            DocTemplate.objects.filter(project__isnull=True, is_builtin=True).values_list("code", flat=True)
        )
        expected = {
            "executive_summary",
            "technical_reference",
            "data_dictionary",
            "kpi_specification",
            "handover",
            "blank",
        }
        self.assertTrue(expected.issubset(codes), f"missing built-in templates: {expected - codes}")

    def test_builtin_themes_seeded(self):
        self.assertTrue(
            DocTheme.objects.filter(project__isnull=True, is_builtin=True).exists(),
            "expected at least one built-in theme",
        )

    def test_template_structure_uses_known_block_types(self):
        known = set(BlockType.values)
        for template in DocTemplate.objects.filter(project__isnull=True):
            for section in template.structure:
                self.assertIn(
                    section["block_type"],
                    known,
                    f"template {template.code} references unknown block {section['block_type']}",
                )

    def test_seed_data_uses_known_block_types(self):
        """seeds.py itself, independent of what the migrations wrote."""
        from .seeds import TEMPLATES, THEMES

        known = set(BlockType.values)
        for template in TEMPLATES:
            for section in template["structure"]:
                self.assertIn(section["block_type"], known, f"{template['code']}: {section['block_type']}")
        self.assertIn("sourceiq_default", {theme["code"] for theme in THEMES})

    def test_handover_includes_agent_workflows_and_appendix(self):
        handover = DocTemplate.objects.get(project__isnull=True, code="handover")
        block_types = {s["block_type"] for s in handover.structure}
        self.assertIn("agent_workflows", block_types)
        self.assertIn("appendix_raw", block_types)


class DocumentationApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("api")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        self.template = DocTemplate.objects.get(project__isnull=True, code="technical_reference")
        self.theme = DocTheme.objects.get(project__isnull=True, code="sourceiq_default")

    def _create(self, title="Delivery Reference"):
        return self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": title, "template": self.template.id, "theme": self.theme.id, "audience": "technical"},
            format="json",
        )

    def test_list_templates_includes_builtins(self):
        response = self.client.get(f"/api/v1/projects/{self.project.id}/doc-templates/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = {t["code"] for t in response.data}
        self.assertIn("technical_reference", codes)
        self.assertIn("blank", codes)

    def test_list_themes_includes_builtins(self):
        response = self.client.get(f"/api/v1/projects/{self.project.id}/doc-themes/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("sourceiq_default", {t["code"] for t in response.data})

    def test_create_from_template_seeds_sections(self):
        response = self._create()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        document_id = response.data["id"]
        self.assertEqual(response.data["status"], "draft")
        # Sections seeded from the template structure, in order.
        seeded = DocSection.objects.filter(document_id=document_id).order_by("ordinal_position")
        self.assertEqual(seeded.count(), len(self.template.structure))
        self.assertEqual([s.block_type for s in seeded], [e["block_type"] for e in self.template.structure])

    def test_list_excludes_archived(self):
        created = self._create()
        document_id = created.data["id"]
        listed = self.client.get(f"/api/v1/projects/{self.project.id}/doc-documents/")
        self.assertEqual({d["id"] for d in listed.data}, {document_id})
        # Archive (soft-delete) then confirm it drops out of the list. This
        # is its own action — DELETE really deletes (see
        # DocumentDeleteVsArchiveTests).
        archived = self.client.post(f"/api/v1/doc-documents/{document_id}/archive/")
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)
        self.assertTrue(Document.objects.get(id=document_id).is_archived)
        listed_again = self.client.get(f"/api/v1/projects/{self.project.id}/doc-documents/")
        self.assertEqual(listed_again.data, [])

    def test_duplicate_document(self):
        created = self._create()
        document_id = created.data["id"]
        response = self.client.post(f"/api/v1/doc-documents/{document_id}/duplicate/")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["title"], "Delivery Reference (copy)")
        self.assertEqual(response.data["status"], "draft")
        self.assertEqual(len(response.data["sections"]), len(self.template.structure))

    def test_duplicate_title_unique(self):
        self._create()
        response = self._create()  # same title again
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # The repo's custom exception handler flattens ValidationError into
        # {detail, code}; the title clash message surfaces inside detail.
        self.assertIn("already exists", str(response.data))


class DocumentBuildTests(APITestCase):
    def setUp(self):
        from apps.catalog.models import DsColumn, DsTable
        from apps.datasources.models import DataSource, DBType

        self.org, self.owner, self.project = make_project("build")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Sales DB",
            host="db.local",
            port=5432,
            database_name="sales",
            username="dbuser",
            password_encrypted="SUPERSECRET",  # must never reach a snapshot
            created_by=self.owner,
        )
        self.table = DsTable.objects.create(
            datasource=self.datasource,
            schema_name="public",
            table_name="orders",
            description="Orders fact table",
            grain="one row per order",
            business_entity="Order",
            table_role="transaction",
        )
        DsColumn.objects.create(
            ds_table=self.table, name="id", data_type="integer", is_primary_key=True, ordinal_position=1, description="PK"
        )

        template = DocTemplate.objects.get(project__isnull=True, code="technical_reference")
        theme = DocTheme.objects.get(project__isnull=True, code="sourceiq_default")
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Build Me", "template": template.id, "theme": theme.id, "audience": "technical"},
            format="json",
        )
        self.document_id = created.data["id"]

    def test_build_creates_and_versions_snapshot(self):
        first = self.client.post(f"/api/v1/doc-documents/{self.document_id}/build/")
        self.assertEqual(first.status_code, status.HTTP_200_OK, first.data)
        self.assertEqual(first.data["status"], "built")
        self.assertEqual(first.data["current_version"], 1)
        second = self.client.post(f"/api/v1/doc-documents/{self.document_id}/build/")
        self.assertEqual(second.data["current_version"], 2)

    def test_live_preview_renders_real_content(self):
        response = self.client.get(f"/api/v1/doc-documents/{self.document_id}/preview/?live=1")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        html = response.content.decode()
        self.assertIn("Build Me", html)  # cover title
        self.assertIn("orders", html)  # catalog table rendered
        self.assertIn("Sales DB", html)  # datasource rendered

    def test_secret_never_reaches_a_snapshot(self):
        import json

        self.client.post(f"/api/v1/doc-documents/{self.document_id}/build/")
        rendered = self.client.get(f"/api/v1/doc-documents/{self.document_id}/preview/").content.decode()
        self.assertNotIn("SUPERSECRET", rendered)
        content = Document.objects.get(id=self.document_id).current_snapshot.content
        self.assertNotIn("SUPERSECRET", json.dumps(content))

    def test_coverage_endpoint(self):
        response = self.client.get(f"/api/v1/projects/{self.project.id}/documentation-coverage/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["score"]["tables_total"], 1)
        self.assertIn("columns", response.data)


class DocumentSectionsApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("sections")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        template = DocTemplate.objects.get(project__isnull=True, code="blank")  # 1 section: cover
        theme = DocTheme.objects.get(project__isnull=True, code="sourceiq_default")
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Editable", "template": template.id, "theme": theme.id},
            format="json",
        )
        self.document_id = created.data["id"]

    def _add(self, block_type, **extra):
        return self.client.post(
            f"/api/v1/doc-documents/{self.document_id}/sections/",
            {"block_type": block_type, **extra},
            format="json",
        )

    def test_add_section_appends(self):
        response = self._add("rich_text", title="Intro", body_markdown="Hello")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["ordinal_position"], 1)  # after the seeded cover (0)
        sections = DocSection.objects.filter(document_id=self.document_id)
        self.assertEqual(sections.count(), 2)

    def test_update_section(self):
        section_id = self._add("rich_text", title="Intro").data["id"]
        response = self.client.patch(
            f"/api/v1/doc-sections/{section_id}/",
            {"title": "Context", "is_included": False, "body_markdown": "Updated"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        section = DocSection.objects.get(id=section_id)
        self.assertEqual(section.title, "Context")
        self.assertFalse(section.is_included)
        self.assertEqual(section.body_markdown, "Updated")

    def test_delete_section(self):
        section_id = self._add("glossary").data["id"]
        response = self.client.delete(f"/api/v1/doc-sections/{section_id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(DocSection.objects.filter(id=section_id).exists())

    def test_reorder_sections(self):
        cover = DocSection.objects.get(document_id=self.document_id, block_type="cover")
        second = self._add("glossary").data["id"]
        third = self._add("rich_text").data["id"]
        new_order = [third, cover.id, second]
        response = self.client.put(
            f"/api/v1/doc-documents/{self.document_id}/sections/order/",
            {"order": new_order},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        ordered = list(
            DocSection.objects.filter(document_id=self.document_id).order_by("ordinal_position").values_list("id", flat=True)
        )
        self.assertEqual(ordered, new_order)

    def test_reorder_rejects_wrong_ids(self):
        cover = DocSection.objects.get(document_id=self.document_id, block_type="cover")
        response = self.client.put(
            f"/api/v1/doc-documents/{self.document_id}/sections/order/",
            {"order": [cover.id, 99999]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DocumentExportTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("export")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        template = DocTemplate.objects.get(project__isnull=True, code="blank")
        theme = DocTheme.objects.get(project__isnull=True, code="sourceiq_default")
        self.document_id = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Exportable", "template": template.id, "theme": theme.id},
            format="json",
        ).data["id"]

    def _request_export(self, fmt):
        return self.client.post(
            f"/api/v1/doc-documents/{self.document_id}/exports/", {"format": fmt}, format="json"
        )

    def test_html_export_runs_and_is_downloadable(self):
        from apps.documentation.tasks import render_export

        response = self._request_export("html")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED, response.data)
        export_id = response.data["id"]
        # Auto-built a snapshot on export (document had none).
        self.assertTrue(Document.objects.get(id=self.document_id).current_snapshot_id)

        render_export(export_id)  # run the task body synchronously
        export = DocExport.objects.get(id=export_id)
        self.assertEqual(export.status, DocExport.Status.READY, export.error_message)
        self.assertTrue(export.file)

        download = self.client.get(f"/api/v1/doc-exports/{export_id}/download/")
        self.assertEqual(download.status_code, status.HTTP_200_OK)
        self.assertIn("attachment", download["Content-Disposition"])

    def test_pdf_export_produces_a_pdf(self):
        from apps.documentation.tasks import render_export

        export_id = self._request_export("pdf").data["id"]
        render_export(export_id)
        export = DocExport.objects.get(id=export_id)
        self.assertEqual(export.status, DocExport.Status.READY, export.error_message)
        with export.file.open("rb") as handle:
            self.assertTrue(handle.read(4).startswith(b"%PDF"))

    def test_docx_export_produces_a_word_file(self):
        from apps.documentation.tasks import render_export

        export_id = self._request_export("docx").data["id"]
        render_export(export_id)
        export = DocExport.objects.get(id=export_id)
        self.assertEqual(export.status, DocExport.Status.READY, export.error_message)
        self.assertTrue(export.file.name.endswith(".docx"))
        with export.file.open("rb") as handle:
            # .docx is a zip container; "PK" is the zip magic.
            self.assertTrue(handle.read(2).startswith(b"PK"))

        download = self.client.get(f"/api/v1/doc-exports/{export_id}/download/")
        self.assertEqual(download.status_code, status.HTTP_200_OK)
        self.assertIn("attachment", download["Content-Disposition"])

    def test_unsupported_format_rejected(self):
        # Markdown is declared on the model but has no renderer yet.
        response = self._request_export("md")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DocumentDeleteVsArchiveTests(APITestCase):
    """Delete and Archive are two distinct actions.

    `DELETE` really deletes, archiving is `POST .../archive/`, and both are
    offered on the card.
    """

    def setUp(self):
        self.org, self.owner, self.project = make_project("deldoc")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        self.theme = DocTheme.objects.filter(project__isnull=True).first()

    def _document(self, title="Doc"):
        return Document.objects.create(
            project=self.project, theme=self.theme, title=title, created_by=self.owner
        )

    def test_archive_hides_the_document_without_destroying_it(self):
        document = self._document("To archive")
        response = self.client.post(f"/api/v1/doc-documents/{document.id}/archive/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        document.refresh_from_db()
        self.assertTrue(document.is_archived)
        self.assertIsNotNone(document.archived_at)
        self.assertEqual(document.status, Document.Status.ARCHIVED)
        listing = self.client.get(f"/api/v1/projects/{self.project.id}/doc-documents/")
        self.assertNotIn(document.id, [row["id"] for row in listing.data])

    def test_delete_really_removes_the_document_and_its_builds(self):
        from apps.documentation.builder import build_snapshot

        document = self._document("To delete")
        DocSection.objects.create(document=document, block_type=BlockType.COVER, ordinal_position=0)
        snapshot = build_snapshot(document, user=self.owner)

        response = self.client.delete(f"/api/v1/doc-documents/{document.id}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Document.objects.filter(pk=document.id).exists())
        self.assertFalse(DocSnapshot.objects.filter(pk=snapshot.id).exists())
        self.assertFalse(DocSection.objects.filter(document_id=document.id).exists())

    def test_delete_also_removes_the_exported_files(self):
        """A FileField row cascading away does not remove the file it points at —
        an orphan in media/ with nothing left pointing at it."""
        from django.core.files.base import ContentFile

        from apps.documentation.builder import build_snapshot

        document = self._document("With exports")
        DocSection.objects.create(document=document, block_type=BlockType.COVER, ordinal_position=0)
        snapshot = build_snapshot(document, user=self.owner)
        export = DocExport.objects.create(
            snapshot=snapshot, format=DocExport.Format.HTML, status=DocExport.Status.READY
        )
        export.file.save("doc.html", ContentFile(b"<html></html>"), save=True)
        storage, name = export.file.storage, export.file.name
        self.assertTrue(storage.exists(name))

        self.client.delete(f"/api/v1/doc-documents/{document.id}/")

        self.assertFalse(DocExport.objects.filter(pk=export.id).exists())
        self.assertFalse(storage.exists(name))

    def test_deleting_another_projects_document_is_refused(self):
        _, other_owner, other_project = make_project("otherdel")
        other_theme = DocTheme.objects.filter(project__isnull=True).first()
        foreign = Document.objects.create(
            project=other_project, theme=other_theme, title="Not yours", created_by=other_owner
        )
        response = self.client.delete(f"/api/v1/doc-documents/{foreign.id}/")
        self.assertIn(response.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND))
        self.assertTrue(Document.objects.filter(pk=foreign.id).exists())


class DocxRendererTests(TestCase):
    """Structural parity with the HTML renderer (spec §6): same blocks, real
    Word constructs. Never a pixel comparison — the two renderers deliberately
    differ in layout."""

    def render(self, content):
        from io import BytesIO

        from docx import Document as DocxDocument

        from .renderers.docx import render_docx

        return DocxDocument(BytesIO(render_docx(content)))

    def test_headings_tables_and_text_come_from_the_block_json(self):
        document = self.render(
            {
                "document": {"title": "Client documentation"},
                "labels": {"member": "Member", "role": "Role"},
                "blocks": [
                    {"block_type": "cover", "data": {"title": "Client documentation", "project_name": "Warehouse"}},
                    {"block_type": "rich_text", "title": "Introduction", "body_markdown": "First para.\n\nSecond para."},
                    {
                        "block_type": "project_overview",
                        "title": "Project overview",
                        "data": {"organization": "Acme", "members": [{"name": "Ada", "role": "owner"}]},
                    },
                ],
            }
        )

        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("Client documentation", text)
        self.assertIn("First para.", text)
        self.assertIn("Second para.", text)
        self.assertIn("Introduction", [p.text for p in document.paragraphs])

        self.assertEqual(len(document.tables), 1)  # the members table
        header = [cell.text for cell in document.tables[0].rows[0].cells]
        self.assertEqual(header, ["Member", "Role"])
        self.assertEqual([cell.text for cell in document.tables[0].rows[1].cells], ["Ada", "owner"])

    def test_headings_use_real_word_styles_so_the_native_toc_can_find_them(self):
        document = self.render(
            {
                "blocks": [
                    {"block_type": "toc", "title": "Contents", "data": {}},
                    {
                        "block_type": "catalog_table_detail",
                        "title": "Table details",
                        "data": {"tables": [{"table": "public.orders", "columns": []}]},
                    },
                ]
            }
        )

        styles = {p.style.name for p in document.paragraphs if p.text}
        self.assertIn("Heading 1", styles)  # block titles
        self.assertIn("Heading 2", styles)  # per-table headings

        # The TOC is a Word field, not a copied list of titles.
        self.assertIn("TOC", document.element.xml)
        self.assertIn("fldChar", document.element.xml)

    def test_an_unimplemented_block_renders_a_visible_placeholder(self):
        document = self.render(
            {
                "labels": {"placeholder_block": "Not rendered yet"},
                # Every declared block type now has a writer, so the fallback
                # is exercised with a type that does not exist yet — which is
                # what it is really for: a block added to the model ahead of its
                # renderers must degrade visibly, not vanish.
                "blocks": [{"block_type": "some_future_block", "title": "Future", "data": {}}],
            }
        )

        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("Future", text)
        self.assertIn("Not rendered yet", text)
        self.assertIn("some_future_block", text)

    def test_labels_follow_the_snapshot_language(self):
        content = {
            "labels": {"member": "Membre", "role": "Rôle"},
            "blocks": [
                {
                    "block_type": "project_overview",
                    "title": "Présentation",
                    "data": {"members": [{"name": "Ada", "role": "owner"}]},
                }
            ],
        }
        document = self.render(content)
        self.assertEqual([cell.text for cell in document.tables[0].rows[0].cells], ["Membre", "Rôle"])

    def test_every_html_block_branch_has_a_docx_writer(self):
        """The parity rule stated at the top of renderers/docx.py, enforced:
        a block type the HTML template renders must not fall through to the
        placeholder in Word."""
        import re
        from pathlib import Path

        from .renderers.docx import WRITERS

        template = Path(__file__).parent / "templates" / "documentation" / "document.html"
        rendered_in_html = set(re.findall(r"block\.block_type == '([a-z_]+)'", template.read_text(encoding="utf-8")))

        self.assertTrue(rendered_in_html)
        self.assertEqual(rendered_in_html - set(WRITERS), set())


class KpiLineageCollectorTests(TestCase):
    """Blocks: kpi_lineage, kpi_source_documents (spec §3)."""

    def setUp(self):
        from apps.catalog.models import DsColumn, DsTable
        from apps.datasources.models import DataSource, DBType
        from apps.kpis.models import DocResource, KpiDomain, KpiMetricLineage, ProjectKpi

        self.org, self.owner, self.project = make_project("arch")
        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Sales DB",
            host="db.local",
            port=5432,
            database_name="sales",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.ds_table = DsTable.objects.create(datasource=self.datasource, schema_name="public", table_name="orders")
        self.amount = DsColumn.objects.create(
            ds_table=self.ds_table, name="amount", data_type="numeric", ordinal_position=1
        )

        domain = KpiDomain.objects.create(name="Finance")
        self.resource = DocResource.objects.create(
            project=self.project,
            title="Cahier des charges",
            file="documents/spec.pdf",
            file_type=DocResource.FileType.PDF,
            uploaded_by=self.owner,
        )
        self.kpi = ProjectKpi.objects.create(
            project=self.project,
            domain=domain,
            doc_resource=self.resource,
            name="Revenue",
            formula="SUM(amount)",
            granularity="monthly",
            source_excerpt="Monthly revenue, net of returns",
            status=ProjectKpi.Status.VALIDATED,
            created_by=self.owner,
        )
        KpiMetricLineage.objects.create(
            kpi=self.kpi,
            ds_column=self.amount,
            role=KpiMetricLineage.Role.NUMERATOR,
            aggregation=KpiMetricLineage.Aggregation.SUM,
        )
        # A draft KPI: present in the catalog block, absent from lineage.
        ProjectKpi.objects.create(
            project=self.project, domain=domain, name="Draft KPI", created_by=self.owner
        )

    def collect(self, block_type, config=None):
        from .collectors import CollectorContext, collect_block

        theme = DocTheme.objects.filter(project__isnull=True).first()
        # Title is unique per project, and one test collects several blocks.
        document = Document.objects.create(
            project=self.project, theme=theme, title=f"D-{block_type}", created_by=self.owner
        )
        section = DocSection(document=document, block_type=block_type, config=config or {})
        ctx = CollectorContext(document)
        return collect_block(section, ctx), ctx

    def test_kpi_lineage_maps_validated_kpis_to_real_columns(self):
        result, _ = self.collect(BlockType.KPI_LINEAGE)
        entries = result["data"]["entries"]
        self.assertEqual(len(entries), 1)  # the draft KPI is not in here
        self.assertEqual(entries[0]["kpi"], "Revenue")
        self.assertEqual(entries[0]["domain"], "Finance")
        self.assertEqual(entries[0]["columns"][0]["column"], "public.orders.amount")
        self.assertEqual(entries[0]["columns"][0]["aggregation"], "Sum")
        self.assertEqual(entries[0]["columns"][0]["datasource"], "Sales DB")

    def test_kpi_source_documents_keeps_the_verbatim_excerpt(self):
        result, _ = self.collect(BlockType.KPI_SOURCE_DOCUMENTS)
        documents = result["data"]["documents"]
        self.assertEqual(documents[0]["title"], "Cahier des charges")
        self.assertEqual(documents[0]["kpis"][0]["excerpt"], "Monthly revenue, net of returns")
        # The hand-written KPI has no document - listed, not dropped.
        self.assertEqual([k["kpi"] for k in result["data"]["without_document"]], ["Draft KPI"])

    def test_blocks_render_in_html_and_word(self):
        from io import BytesIO

        from docx import Document as DocxDocument

        from .renderers.docx import render_docx
        from .renderers.html import render_document_html

        blocks = []
        for block_type in (BlockType.KPI_LINEAGE, BlockType.KPI_SOURCE_DOCUMENTS):
            result, _ = self.collect(block_type)
            blocks.append({"block_type": block_type.value, "title": block_type.label, "data": result["data"]})
        content = {"document": {"title": "D"}, "blocks": blocks, "labels": {}}

        html = render_document_html(content)
        word = DocxDocument(BytesIO(render_docx(content)))
        word_text = "\n".join(p.text for p in word.paragraphs) + "\n".join(
            cell.text for table in word.tables for row in table.rows for cell in row.cells
        )

        for expected in ("public.orders.amount", "Revenue", "Cahier des charges"):
            self.assertIn(expected, html, f"{expected} missing from HTML")
            self.assertIn(expected, word_text, f"{expected} missing from Word")
        # And neither falls back to the not-implemented placeholder.
        self.assertNotIn("upcoming build step", html)


class SqlAndQualityCollectorTests(TestCase):
    """Blocks: sql_queries, data_quality (spec §3)."""

    def setUp(self):
        from apps.catalog.models import DsColumn, DsTable
        from apps.datasources.models import DataSource, DBType
        from apps.sqldev.models import QueryExec

        self.org, self.owner, self.project = make_project("tier3")
        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Sales DB",
            host="db.local",
            port=5432,
            database_name="sales",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        # orders: profiled, has a PK, one mostly-null column and one constant.
        self.orders = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="orders", row_count=100
        )
        DsColumn.objects.create(
            ds_table=self.orders, name="id", data_type="int", is_primary_key=True, ordinal_position=1
        )
        DsColumn.objects.create(
            ds_table=self.orders,
            name="cancelled_at",
            data_type="timestamp",
            ordinal_position=2,
            profiling_stats={"null_count": 90, "distinct_count": 8},
        )
        DsColumn.objects.create(
            ds_table=self.orders,
            name="currency",
            data_type="text",
            ordinal_position=3,
            profiling_stats={"null_count": 0, "distinct_count": 1},
        )
        # legacy: profiled, empty, no primary key.
        self.legacy = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="legacy", row_count=0
        )
        DsColumn.objects.create(ds_table=self.legacy, name="junk", data_type="text", ordinal_position=1)
        # staging: never profiled.
        self.staging = DsTable.objects.create(
            datasource=self.datasource, schema_name="stg", table_name="staging", row_count=None
        )

        self.final_query = QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            prompt="Total sales per day",
            source_sql="SELECT day, SUM(amount) FROM orders GROUP BY day",
            status=QueryExec.Status.FINAL,
        )
        # A draft and an archived final worksheet: neither is a deliverable.
        QueryExec.objects.create(project=self.project, datasource=self.datasource, source_sql="SELECT 1")
        QueryExec.objects.create(
            project=self.project,
            datasource=self.datasource,
            source_sql="SELECT 2",
            status=QueryExec.Status.FINAL,
            is_archived=True,
        )
        # A second datasource, alphabetically first, with its own final query —
        # its own "Query 1", since the counter is per datasource.
        self.ops = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Ops DB",
            host="db.local",
            port=5432,
            database_name="ops",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        self.ops_query = QueryExec.objects.create(
            project=self.project,
            datasource=self.ops,
            source_sql="SELECT COUNT(*) FROM tickets",
            status=QueryExec.Status.FINAL,
        )

    def collect(self, block_type, config=None):
        from .collectors import CollectorContext, collect_block

        theme = DocTheme.objects.filter(project__isnull=True).first()
        document = Document.objects.create(
            project=self.project, theme=theme, title=f"D-{block_type}", created_by=self.owner
        )
        section = DocSection(document=document, block_type=block_type, config=config or {})
        ctx = CollectorContext(document)
        return collect_block(section, ctx), ctx

    def test_sql_queries_only_ships_finalised_work(self):
        result, ctx = self.collect(BlockType.SQL_QUERIES)
        queries = result["data"]["queries"]

        # Not the draft, not the archived final one.
        self.assertEqual(len(queries), 2)
        sales = next(q for q in queries if q["datasource"] == "Sales DB")
        self.assertEqual(sales["dialect"], "PostgreSQL")
        self.assertEqual(sales["status"], "Final")
        self.assertEqual(sales["prompt"], "Total sales per day")
        self.assertIn("SUM(amount)", sales["source_sql"])
        # Named the same way the SQL Dev tree names it (SQL_DEV.md §17).
        self.assertEqual(sales["name"], f"Query {self.final_query.table_seq}")
        self.assertEqual(ctx.notes, [])

    def test_sql_queries_are_grouped_by_datasource(self):
        result, _ = self.collect(BlockType.SQL_QUERIES)
        queries = result["data"]["queries"]

        # Ordered by datasource name, so each datasource's queries sit together
        # — and the per-datasource "Query n" names stay unambiguous.
        self.assertEqual([q["datasource"] for q in queries], ["Ops DB", "Sales DB"])
        self.assertEqual([q["name"] for q in queries], ["Query 1", f"Query {self.final_query.table_seq}"])

    def test_sql_queries_scope_limits_to_the_selected_datasources(self):
        result, _ = self.collect(BlockType.SQL_QUERIES, {"scope": {"datasource_ids": [self.ops.id]}})
        queries = result["data"]["queries"]

        self.assertEqual([q["datasource"] for q in queries], ["Ops DB"])
        self.assertIn("tickets", queries[0]["source_sql"])

    def test_sql_queries_is_empty_without_a_final_query(self):
        from apps.sqldev.models import QueryExec

        QueryExec.objects.filter(project=self.project).update(status=QueryExec.Status.DRAFT)
        result, _ = self.collect(BlockType.SQL_QUERIES)

        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["data"]["queries"], [])

    def test_data_quality_flags_what_profiling_found(self):
        result, ctx = self.collect(BlockType.DATA_QUALITY)
        data = result["data"]

        self.assertEqual(data["empty_tables"], ["public.legacy"])
        self.assertEqual(data["without_primary_key"], ["public.legacy"])
        self.assertEqual(data["mostly_null"], [{"column": "public.orders.cancelled_at", "null_percent": 90}])
        self.assertEqual(data["constant_columns"], ["public.orders.currency"])
        # A never-profiled table is reported as such, not counted as clean.
        self.assertEqual(data["not_profiled_count"], 1)
        self.assertTrue(any("never been profiled" in note for note in ctx.notes))

    def test_blocks_render_in_html_and_word(self):
        from io import BytesIO

        from docx import Document as DocxDocument

        from .renderers.docx import render_docx
        from .renderers.html import render_document_html

        blocks = []
        for block_type in (BlockType.SQL_QUERIES, BlockType.DATA_QUALITY):
            result, _ = self.collect(block_type)
            blocks.append({"block_type": block_type.value, "title": block_type.label, "data": result["data"]})
        content = {"document": {"title": "D"}, "blocks": blocks, "labels": {}}

        html = render_document_html(content)
        word = DocxDocument(BytesIO(render_docx(content)))
        word_text = "\n".join(p.text for p in word.paragraphs) + "\n".join(
            cell.text for table in word.tables for row in table.rows for cell in row.cells
        )

        for expected in ("SUM(amount)", "Ops DB", "public.orders.cancelled_at", "public.legacy"):
            self.assertIn(expected, html, f"{expected} missing from HTML")
            self.assertIn(expected, word_text, f"{expected} missing from Word")
        self.assertNotIn("upcoming build step", html)


class DiagramRenderingTests(TestCase):
    """diagrams.py — deterministic SVG, no dependency (spec §6)."""

    def test_erd_draws_a_box_per_table_and_an_edge_per_relation(self):
        from .diagrams import render_erd

        svg = render_erd(
            [
                {"id": 1, "label": "public.orders", "datasource": "Sales DB"},
                {"id": 2, "label": "public.customers", "datasource": "Sales DB"},
            ],
            [{"from_id": 1, "to_id": 2}],
        )

        self.assertTrue(svg.startswith("<svg"))
        self.assertEqual(svg.count("<rect"), 2)
        self.assertEqual(svg.count("<path"), 1)
        self.assertIn("public.orders", svg)
        self.assertIn("Sales DB", svg)  # the datasource heading

    def test_an_edge_pointing_outside_the_drawn_set_is_skipped_not_fatal(self):
        from .diagrams import render_erd

        svg = render_erd(
            [{"id": 1, "label": "public.orders", "datasource": "Sales DB"}],
            [{"from_id": 1, "to_id": 999}],  # 999 was truncated away
        )

        self.assertEqual(svg.count("<rect"), 1)
        self.assertEqual(svg.count("<path"), 0)

    def test_table_names_are_xml_escaped(self):
        """Names come from a client's database, so they reach the SVG as data,
        never as markup."""
        from .diagrams import render_erd

        svg = render_erd(
            [{"id": 1, "label": "a<b>&c", "datasource": "ds\"1"}],
            [],
        )

        self.assertNotIn("<b>", svg)
        self.assertIn("&lt;b&gt;", svg)
        self.assertIn("&amp;c", svg)

    def test_rendering_is_deterministic(self):
        """Same input, same picture — otherwise a version diff is pure noise."""
        from .diagrams import render_erd

        tables = [{"id": i, "label": f"t{i}", "datasource": "ds"} for i in range(6)]
        edges = [{"from_id": 1, "to_id": 2}, {"from_id": 3, "to_id": 4}]
        self.assertEqual(render_erd(tables, edges), render_erd(tables, edges))

    def test_empty_input_renders_nothing_rather_than_an_empty_frame(self):
        from .diagrams import render_erd, render_workflow

        self.assertEqual(render_erd([], []), "")
        self.assertEqual(render_workflow([], []), "")

    def test_workflow_uses_the_canvas_positions(self):
        from .diagrams import render_workflow

        svg = render_workflow(
            [
                {"id": 1, "label": "Start", "sublabel": "trigger", "x": 0, "y": 0},
                {"id": 2, "label": "Summarise", "sublabel": "agent", "x": 200, "y": 120},
            ],
            [{"from_id": 1, "to_id": 2}],
        )

        self.assertEqual(svg.count("<rect"), 2)
        self.assertEqual(svg.count("<path"), 1)
        self.assertIn("Summarise", svg)


class DiagramOverlapTests(TestCase):
    """No box may cover another, whatever the user arranged on the canvas.

    Regression cover for a real defect: canvas-positioned diagrams used to
    scale the canvas coordinates straight into the SVG's narrower box without
    checking the boxes still fit. Six nodes the user had spread across one row
    landed 109px apart at 150px wide — each hiding a third of its neighbour.
    Boxes are now snapped to a pitched grid, so overlap is impossible by
    construction rather than merely unlikely.
    """

    def _boxes(self, svg):
        import re

        return [
            (float(x), float(y))
            for x, y in re.findall(r'<rect x="([-0-9.]+)" y="([-0-9.]+)"', svg)
        ]

    def assertNoOverlap(self, svg, expected_count):
        from .diagrams import CANVAS_WIDTH, NODE_HEIGHT, NODE_WIDTH

        boxes = self._boxes(svg)
        self.assertEqual(len(boxes), expected_count)
        for index, (x, y) in enumerate(boxes):
            self.assertGreaterEqual(x, 0, f"box {index} starts off the left edge")
            self.assertLessEqual(x + NODE_WIDTH, CANVAS_WIDTH, f"box {index} runs off the right edge")
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                ax, ay = boxes[i]
                bx, by = boxes[j]
                if abs(ax - bx) < NODE_WIDTH and abs(ay - by) < NODE_HEIGHT:
                    self.fail(f"boxes {i} {boxes[i]} and {j} {boxes[j]} overlap")

    def test_a_wide_workflow_fan_out_does_not_overprint(self):
        from .diagrams import render_workflow

        nodes = [{"id": 0, "label": "start", "x": 0, "y": 0}] + [
            {"id": i, "label": f"branch {i}", "x": i * 200, "y": 200} for i in range(1, 7)
        ]

        self.assertNoOverlap(render_workflow(nodes, []), expected_count=7)

    def test_nodes_left_stacked_on_the_same_spot_are_still_drawn_apart(self):
        """A user who never dragged anything has every node at the same
        position — the diagram must still show all of them."""
        from .diagrams import render_workflow

        nodes = [{"id": i, "label": f"node {i}", "x": 10, "y": 10} for i in range(7)]

        self.assertNoOverlap(render_workflow(nodes, []), expected_count=7)

    def test_no_overlap_at_any_size(self):
        from .diagrams import render_erd, render_workflow

        for count in (1, 2, 3, 4, 5, 9, 17, 40):
            with self.subTest(count=count):
                nodes = [
                    {"id": i, "label": f"n{i}", "x": (i * 137) % 1500, "y": (i * 91) % 900}
                    for i in range(count)
                ]
                self.assertNoOverlap(render_workflow(nodes, []), expected_count=count)

                tables = [
                    {"id": i, "label": f"t{i}", "datasource": f"ds{i % 3}"} for i in range(count)
                ]
                self.assertNoOverlap(render_erd(tables, []), expected_count=count)

    def test_the_canvas_is_tall_enough_for_every_row_it_draws(self):
        """A height that under-counts the rows clips the bottom boxes away."""
        import re

        from .diagrams import NODE_HEIGHT, render_workflow

        nodes = [{"id": i, "label": f"n{i}", "x": (i * 211) % 900, "y": (i * 67) % 700} for i in range(23)]
        svg = render_workflow(nodes, [])

        height = float(re.search(r'viewBox="0 0 [0-9.]+ ([0-9.]+)"', svg).group(1))
        lowest = max(y for _, y in self._boxes(svg))
        self.assertGreaterEqual(height, lowest + NODE_HEIGHT)

    def test_the_block_is_centred_rather_than_hugging_the_left_edge(self):
        """Three 150px boxes never fill a 720px column; left-aligning them
        leaves a lopsided margin that reads as a clipped diagram."""
        from .diagrams import CANVAS_WIDTH, NODE_WIDTH, render_workflow

        nodes = [{"id": i, "label": f"n{i}", "x": i * 200, "y": 0} for i in range(3)]
        boxes = self._boxes(render_workflow(nodes, []))

        left = min(x for x, _ in boxes)
        right = max(x for x, _ in boxes) + NODE_WIDTH
        self.assertAlmostEqual(left, CANVAS_WIDTH - right, delta=1)

    def test_columns_stay_aligned_between_rows_of_different_widths(self):
        """Centring row by row would stagger the columns; the block moves as
        one piece so a short row still lines up with a full one."""
        from .diagrams import render_workflow

        nodes = [{"id": 0, "label": "top", "x": 0, "y": 0}] + [
            {"id": i, "label": f"n{i}", "x": i * 200, "y": 400} for i in range(1, 4)
        ]
        boxes = self._boxes(render_workflow(nodes, []))

        columns = {round(x) for x, _ in boxes}
        # 4 boxes, 2 rows, but only 3 distinct x positions — the lone box on
        # its row shares a column with one of the three below it.
        self.assertEqual(len(columns), 3)

    def test_packing_stays_deterministic_and_ignores_input_order(self):
        """Same arrangement, same picture — a v3/v4 diff must not be noise."""
        from .diagrams import render_workflow

        nodes = [
            {"id": i, "label": f"n{i}", "x": (i * 137) % 1500, "y": (i * 91) % 900} for i in range(12)
        ]

        self.assertEqual(render_workflow(nodes, []), render_workflow(nodes, []))
        self.assertEqual(render_workflow(nodes, []), render_workflow(list(reversed(nodes)), []))


class DiagramBlockTests(TestCase):
    """The diagram blocks end to end: collector -> HTML (picture) and Word
    (same graph as a table)."""

    def setUp(self):
        from apps.agents_studio.models import WorkflowDefinition, WorkflowEdge, WorkflowNode
        from apps.catalog.models import DsColumn, DsTable, TableRelation
        from apps.datasources.models import DataSource, DBType

        self.org, self.owner, self.project = make_project("diagrams")
        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        datasource = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Sales DB",
            host="db.local",
            port=5432,
            database_name="sales",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        orders = DsTable.objects.create(datasource=datasource, schema_name="public", table_name="orders")
        customers = DsTable.objects.create(datasource=datasource, schema_name="public", table_name="customers")
        order_customer = DsColumn.objects.create(
            ds_table=orders, name="customer_id", data_type="int", ordinal_position=1
        )
        customer_id = DsColumn.objects.create(
            ds_table=customers, name="id", data_type="int", is_primary_key=True, ordinal_position=1
        )
        TableRelation.objects.create(from_column=order_customer, to_column=customer_id)

        workflow = WorkflowDefinition.objects.create(project=self.project, name="Nightly refresh")
        start = WorkflowNode.objects.create(workflow=workflow, node_type="agent", label="Extract", position_x=0, position_y=0)
        end = WorkflowNode.objects.create(workflow=workflow, node_type="agent", label="Load", position_x=200, position_y=150)
        WorkflowEdge.objects.create(workflow=workflow, source_node=start, target_node=end)

    def collect(self, block_type, config=None):
        from .collectors import CollectorContext, collect_block

        theme = DocTheme.objects.filter(project__isnull=True).first()
        document = Document.objects.create(
            project=self.project, theme=theme, title=f"D-{block_type}", created_by=self.owner
        )
        section = DocSection(document=document, block_type=block_type, config=config or {})
        ctx = CollectorContext(document)
        return collect_block(section, ctx), ctx

    def test_catalog_erd_carries_both_a_picture_and_an_edge_list(self):
        result, _ = self.collect(BlockType.CATALOG_ERD)
        data = result["data"]

        self.assertIn("<svg", data["svg"])
        self.assertEqual(data["table_count"], 2)
        self.assertEqual(len(data["edges"]), 1)
        self.assertEqual(data["edges"][0]["from"], "public.orders.customer_id")

    def test_agent_workflows_draws_the_graph_and_lists_the_steps(self):
        result, _ = self.collect(BlockType.AGENT_WORKFLOWS)
        workflow = result["data"]["workflows"][0]

        self.assertEqual(workflow["name"], "Nightly refresh")
        self.assertEqual(workflow["node_count"], 2)
        self.assertIn("<svg", workflow["svg"])
        steps = {step["label"]: step["next"] for step in workflow["steps"]}
        self.assertEqual(steps["Extract"], "Load")
        self.assertEqual(steps["Load"], "")

    def test_html_shows_the_picture_and_word_shows_the_same_graph_as_a_table(self):
        from io import BytesIO

        from docx import Document as DocxDocument

        from .renderers.docx import render_docx
        from .renderers.html import render_document_html

        blocks = []
        for block_type in (BlockType.CATALOG_ERD, BlockType.AGENT_WORKFLOWS):
            result, _ = self.collect(block_type)
            blocks.append({"block_type": block_type.value, "title": block_type.label, "data": result["data"]})
        content = {"document": {"title": "D"}, "blocks": blocks, "labels": {}}

        html = render_document_html(content)
        word = DocxDocument(BytesIO(render_docx(content)))
        word_text = "\n".join(p.text for p in word.paragraphs) + "\n".join(
            cell.text for table in word.tables for row in table.rows for cell in row.cells
        )

        # HTML/PDF: the real picture, not escaped into visible markup.
        self.assertIn("<svg", html)
        self.assertNotIn("&lt;svg", html)
        # Word: no picture, but the same relationships as text.
        self.assertNotIn("<svg", word_text)
        for expected in ("public.orders.customer_id", "Nightly refresh", "Extract"):
            self.assertIn(expected, word_text, f"{expected} missing from Word")
        self.assertNotIn("upcoming build step", html)


class AppendixRawTests(TestCase):
    """appendix_raw — the last block of the catalogue (spec §3)."""

    def setUp(self):
        from apps.catalog.models import DsColumn, DsTable
        from apps.datasources.models import DataSource, DBType

        self.org, self.owner, self.project = make_project("appendix")
        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        self.datasource = DataSource.objects.create(
            project=self.project,
            db_type=dbtype,
            name="Sales DB",
            host="db.local",
            port=5432,
            database_name="sales",
            username="dbuser",
            password_encrypted="SUPERSECRET",
            created_by=self.owner,
        )
        table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="orders", description="Orders"
        )
        DsColumn.objects.create(
            ds_table=table, name="id", data_type="int", is_primary_key=True, ordinal_position=1
        )

    def collect(self, config=None):
        from .collectors import CollectorContext, collect_block

        theme = DocTheme.objects.filter(project__isnull=True).first()
        document = Document.objects.create(
            project=self.project, theme=theme, title=f"D-{id(config)}", created_by=self.owner
        )
        section = DocSection(document=document, block_type=BlockType.APPENDIX_RAW, config=config or {})
        ctx = CollectorContext(document)
        return collect_block(section, ctx), ctx

    def test_appends_the_catalog_export_as_json(self):
        result, _ = self.collect()
        datasets = result["data"]["datasets"]

        self.assertEqual(len(datasets), 1)
        self.assertEqual(datasets[0]["format"], "json")
        self.assertIn("Sales DB", datasets[0]["name"])
        payload = json.loads(datasets[0]["content"])
        # The same shape the Catalog export endpoint serves — reused, not
        # re-implemented.
        self.assertEqual(set(payload), {"datasource", "tables", "columns", "relations"})
        self.assertEqual(payload["tables"][0]["table_name"], "orders")

    def test_the_datasource_password_never_reaches_the_appendix(self):
        result, _ = self.collect()
        self.assertNotIn("SUPERSECRET", result["data"]["datasets"][0]["content"])

    def test_a_long_export_is_truncated_and_says_so(self):
        result, ctx = self.collect({"limit": 120})
        dataset = result["data"]["datasets"][0]

        self.assertEqual(len(dataset["content"]), 120)
        self.assertGreater(dataset["truncated"], 0)
        self.assertEqual(dataset["full_length"], 120 + dataset["truncated"])
        self.assertTrue(any("truncated" in note for note in ctx.notes))

    def test_scope_limits_the_appendix_to_the_selected_datasources(self):
        from apps.datasources.models import DataSource

        other = DataSource.objects.create(
            project=self.project,
            db_type=self.datasource.db_type,
            name="Ops DB",
            host="h",
            port=5432,
            database_name="ops",
            username="u",
            password_encrypted="x",
            created_by=self.owner,
        )
        result, _ = self.collect({"scope": {"datasource_ids": [other.id]}})

        self.assertEqual([d["name"] for d in result["data"]["datasets"]], ["catalog — Ops DB"])

    def test_renders_in_html_and_word(self):
        from io import BytesIO

        from docx import Document as DocxDocument

        from .renderers.docx import render_docx
        from .renderers.html import render_document_html

        result, _ = self.collect()
        content = {
            "document": {"title": "D"},
            "labels": {},
            "blocks": [
                {"block_type": "appendix_raw", "title": "Appendices", "data": result["data"]}
            ],
        }

        html = render_document_html(content)
        word = DocxDocument(BytesIO(render_docx(content)))
        word_text = "\n".join(p.text for p in word.paragraphs)

        self.assertIn("orders", html)
        self.assertIn("orders", word_text)
        self.assertNotIn("SUPERSECRET", html)
        self.assertNotIn("SUPERSECRET", word_text)
        self.assertNotIn("upcoming build step", html)

    def test_every_declared_block_type_now_has_a_collector(self):
        """The catalogue is complete: no block type falls back to the
        placeholder any more."""
        from .collectors import COLLECTORS

        declared = {value for value, _ in BlockType.choices}
        self.assertEqual(declared - set(COLLECTORS), set())
