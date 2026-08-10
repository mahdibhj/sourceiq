"""Tests for the FR/EN language selector (spec §12.4 "Multilingue FR/EN").

What is asserted, and what is deliberately not: the *product's* wording follows
`Document.language` (section titles, table headers, empty states); the *user's*
own content never changes language, because translating it would need an LLM and
this module makes none.
"""

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import DsColumn, DsTable
from apps.datasources.models import DataSource, DBType

from .builder import build_snapshot, resolve_content, resolve_html
from .labels import default_title, labels_for
from .models import BlockType, DocSection, DocTemplate, DocTheme, Document
from .renderers.html import render_document_html
from .tests import make_project


class LabelsTests(TestCase):
    def test_a_missing_french_label_falls_back_to_english(self):
        """A label added to a template must never render as an empty cell in the
        other language."""
        en, fr = labels_for("en"), labels_for("fr")
        self.assertEqual(set(fr), set(en))
        self.assertEqual(fr["table"], "Table")
        self.assertEqual(fr["no_datasources"], "Aucune source de données.")

    def test_an_unknown_language_falls_back_to_english(self):
        self.assertEqual(labels_for("de"), labels_for("en"))
        self.assertEqual(labels_for(""), labels_for("en"))
        self.assertEqual(labels_for(None), labels_for("en"))

    def test_block_default_titles_follow_the_language(self):
        self.assertEqual(default_title(BlockType.CATALOG_TABLE_LIST, "en"), "Tables")
        self.assertEqual(default_title(BlockType.CATALOG_TABLE_LIST, "fr"), "Liste des tables")
        self.assertEqual(default_title("not_a_block", "fr"), "")


class LanguageAwareBuildTests(TestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("lang")
        self.theme = DocTheme.objects.filter(project__isnull=True).first()
        dbtype, _ = DBType.objects.get_or_create(
            code="postgresql", defaults={"name": "PostgreSQL", "driver": "psycopg", "default_port": 5432}
        )
        self.datasource = DataSource.objects.create(
            project=self.project, db_type=dbtype, name="Sales DB", host="db.local", port=5432,
            database_name="sales", username="dbuser", password_encrypted="x", created_by=self.owner,
        )
        table = DsTable.objects.create(
            datasource=self.datasource, schema_name="public", table_name="orders",
            description="Table de faits des commandes", grain="une ligne par commande",
            business_entity="Order", table_role="transaction",
        )
        DsColumn.objects.create(
            ds_table=table, name="id", data_type="integer", is_primary_key=True, ordinal_position=1,
            description="Clé primaire",
        )

    def _document(self, language):
        document = Document.objects.create(
            project=self.project, theme=self.theme, title=f"Doc {language}", language=language,
            created_by=self.owner,
        )
        # Blank titles — exactly what the built-in templates seed, so the block
        # defaults (and thus the language) apply.
        DocSection.objects.create(document=document, block_type=BlockType.CATALOG_TABLE_LIST, ordinal_position=0)
        DocSection.objects.create(document=document, block_type=BlockType.DATASOURCE_OVERVIEW, ordinal_position=1)
        return document

    def test_a_french_document_renders_french_titles_and_headers(self):
        html = resolve_html(self._document("fr"))
        self.assertIn("Liste des tables", html)
        self.assertIn("Fraîcheur", html)  # a table header
        self.assertIn("Hôte / BDD", html)
        self.assertNotIn("Freshness", html)

    def test_an_english_document_renders_english_titles_and_headers(self):
        html = resolve_html(self._document("en"))
        self.assertIn("Freshness", html)
        self.assertIn("Host / DB", html)
        self.assertNotIn("Fraîcheur", html)

    def test_the_users_own_content_is_never_translated(self):
        """The boundary of the feature: what the user authored stays as authored,
        even when every label around it switches to English."""
        html = resolve_html(self._document("en"))
        self.assertIn("Host / DB", html)  # the label did switch...
        self.assertIn("une ligne par commande", html)  # ...the grain the user wrote did not
        self.assertIn("Sales DB", html)

    def test_a_hand_written_section_title_wins_over_the_language_default(self):
        document = self._document("en")
        section = document.sections.get(block_type=BlockType.CATALOG_TABLE_LIST)
        section.title = "Mes tables à moi"
        section.save(update_fields=["title"])
        html = resolve_html(document)
        self.assertIn("Mes tables à moi", html)
        self.assertNotIn("<h2>Tables</h2>", html)

    def test_the_html_lang_attribute_follows_the_language(self):
        self.assertIn('<html lang="fr">', resolve_html(self._document("fr")))
        self.assertIn('<html lang="en">', resolve_html(self._document("en")))

    def test_labels_are_frozen_into_the_snapshot(self):
        """A snapshot is immutable: re-rendering one built in French must stay
        French even after the document is switched to English."""
        document = self._document("fr")
        snapshot = build_snapshot(document, user=self.owner)
        self.assertEqual(snapshot.content["labels"]["freshness"], "Fraîcheur")

        document.language = Document.Language.EN
        document.save(update_fields=["language"])

        self.assertIn("Fraîcheur", render_document_html(snapshot.content))
        self.assertIn("Freshness", resolve_html(document))  # the live view did move

    def test_a_snapshot_predating_labels_still_renders(self):
        """Backward compatibility: content built before this feature has no
        `labels` key at all."""
        content = resolve_content(self._document("fr"))
        content.pop("labels")
        html = render_document_html(content)
        self.assertIn("Fraîcheur", html)  # recovered from content["document"]["language"]

        content["document"].pop("language")
        self.assertIn("Freshness", render_document_html(content))  # last resort: English


class LanguageApiTests(APITestCase):
    def setUp(self):
        self.org, self.owner, self.project = make_project("langapi")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        self.theme = DocTheme.objects.filter(project__isnull=True).first()
        # A built-in template that actually contains a `toc` block — the assertion
        # below reads its rendered title, so picking any template would make the
        # test depend on alphabetical ordering.
        self.template = next(
            t
            for t in DocTemplate.objects.filter(project__isnull=True)
            if any(entry.get("block_type") == "toc" for entry in (t.structure or []))
        )

    def test_a_document_is_created_in_the_requested_language(self):
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Handover", "template": self.template.id, "theme": self.theme.id, "language": "en"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["language"], "en")

    def test_the_language_can_be_switched_after_creation(self):
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Handover", "template": self.template.id, "theme": self.theme.id, "language": "fr"},
            format="json",
        )
        document_id = created.data["id"]
        response = self.client.patch(
            f"/api/v1/doc-documents/{document_id}/", {"language": "en"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(Document.objects.get(pk=document_id).language, "en")

    def test_an_unsupported_language_is_rejected(self):
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Nope", "template": self.template.id, "theme": self.theme.id, "language": "de"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_builtin_template_sections_are_seeded_titleless_so_they_follow_the_language(self):
        """The seed does not hard-code French titles (see seeds.py)."""
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "EN doc", "template": self.template.id, "theme": self.theme.id, "language": "en"},
            format="json",
        )
        document = Document.objects.get(pk=created.data["id"])
        self.assertTrue(document.sections.exists())
        # `set()`, not `.distinct()`: DocSection's Meta ordering puts
        # ordinal_position/id in the SELECT, so DISTINCT would never collapse.
        self.assertEqual(set(document.sections.values_list("title", flat=True)), {""})

        preview = self.client.get(f"/api/v1/doc-documents/{document.id}/preview/?live=1")
        self.assertEqual(preview.status_code, status.HTTP_200_OK)
        html = preview.content.decode()
        self.assertIn("Contents", html)
        self.assertNotIn("Sommaire", html)


class SeedTitleCoverageTests(TestCase):
    """A section title seeded by *any* built-in template must be recognised as
    a default, not left in French forever.

    A past bug shipped because the list of seed literals was hand-written from
    one template. This asserts against the templates themselves, so a future
    seed change that adds a literal title fails here instead of in the app.
    """

    def test_no_builtin_template_hard_codes_a_defaultable_title(self):
        from .seeds import TEMPLATES

        offenders = []
        for template in DocTemplate.objects.filter(is_builtin=True, project__isnull=True):
            for entry in template.structure or []:
                title = entry.get("title")
                block_type = entry.get("block_type")
                if not title:
                    continue
                if block_type == "rich_text":
                    # A real heading — must carry both languages.
                    self.assertIsInstance(title, dict, f"{template.code}: {title}")
                    self.assertEqual(set(title), {"fr", "en"})
                    continue
                offenders.append((template.code, block_type, title))
        self.assertEqual(offenders, [], "these titles will never follow the document's language")
        # And every defaultable block the seed uses has a translation.
        seeded = {entry["block_type"] for template in TEMPLATES for entry in template["structure"]}
        for block_type in seeded - {BlockType.RICH_TEXT, BlockType.PAGE_BREAK}:
            self.assertTrue(default_title(block_type, "fr"), block_type)
            self.assertTrue(default_title(block_type, "en"), block_type)

    def test_the_kpi_catalog_title_follows_the_language(self):
        """The exact symptom that was reported."""
        self.assertEqual(default_title(BlockType.KPI_CATALOG, "fr"), "Catalogue des KPIs")
        self.assertEqual(default_title(BlockType.KPI_CATALOG, "en"), "KPI catalog")


class RichTextTemplateTitleTests(APITestCase):
    """A built-in rich_text heading is seeded in the document's own language."""

    def setUp(self):
        self.org, self.owner, self.project = make_project("richtext")
        login = self.client.post(
            "/api/v1/auth/login/", {"username": self.owner.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        self.theme = DocTheme.objects.filter(project__isnull=True).first()
        self.template = DocTemplate.objects.get(project__isnull=True, code="executive_summary")

    def _titles(self, language):
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {
                "title": f"Exec {language}",
                "template": self.template.id,
                "theme": self.theme.id,
                "language": language,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        document = Document.objects.get(pk=response.data["id"])
        return set(document.sections.filter(block_type=BlockType.RICH_TEXT).values_list("title", flat=True))

    def test_rich_text_headings_are_seeded_in_the_documents_language(self):
        self.assertEqual(self._titles("fr"), {"Contexte", "Recommandations"})
        self.assertEqual(self._titles("en"), {"Context", "Recommendations"})

    def test_the_kpi_section_is_titleless_so_it_follows_the_language(self):
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/doc-documents/",
            {"title": "Exec EN", "template": self.template.id, "theme": self.theme.id, "language": "en"},
            format="json",
        )
        document = Document.objects.get(pk=response.data["id"])
        self.assertEqual(document.sections.get(block_type=BlockType.KPI_CATALOG).title, "")
        html = resolve_html(document)
        self.assertIn("KPI catalog", html)
        self.assertNotIn("Catalogue des KPIs", html)
