"""Rendered-document labels, per language (spec §12.4 "Multilingue FR/EN").

What a language selector can and cannot do here, stated once so the boundary is
never ambiguous:

* **Translated** — everything the *product* writes: block default titles, table
  headers, stat-tile captions, empty states, the build-notes heading. That is
  this file.
* **Not translated** — everything the *user* wrote: catalog and column
  descriptions, KPI names and formulas, business entities, rich-text bodies,
  the document's own title. Those stay in the language they were authored in.
  Translating them would need an LLM call, and this module makes none by design
  (spec §1: pure assembly of already-validated data). Same posture as the spec's
  own note: "les descriptions restent dans leur langue d'origine".

`en` is the reference set. `fr` may omit a key; `labels_for` falls back to the
English string rather than rendering an empty cell, so adding a label to a
template can never silently blank out one language.
"""

DEFAULT_LANGUAGE = "en"

# Block default titles — used when a DocSection leaves `title` blank, which is
# what the built-in templates do so their sections follow the document's own
# language (see seeds.py). A title the user typed by hand always wins.
_EN = {
    # Block default titles (keys are BlockType values, prefixed to keep one flat
    # namespace with the chrome below without risking a collision).
    "title.cover": "Cover",
    "title.toc": "Contents",
    "title.rich_text": "Section",
    "title.page_break": "",
    "title.project_overview": "Project overview",
    "title.datasource_overview": "Data sources",
    "title.catalog_summary": "Catalog summary",
    "title.catalog_table_list": "Tables",
    "title.catalog_table_detail": "Table details",
    "title.catalog_relations": "Relations",
    "title.catalog_erd": "ERD",
    "title.data_quality": "Data quality",
    "title.datasource_documents": "Source documentation",
    "title.doc_insights": "Documented business rules",
    "title.kpi_catalog": "KPI catalog",
    "title.kpi_lineage": "KPI lineage",
    "title.kpi_source_documents": "KPI source documents",
    "title.sql_queries": "SQL queries",
    "title.agent_workflows": "Agent workflows",
    "title.glossary": "Glossary",
    "title.coverage_report": "Documentation coverage",
    "title.appendix_raw": "Appendices",
    # Chrome
    "build_notes": "Build notes",
    # Rendered as "<text> (block_type)" — DTL has no string interpolation, so the
    # block type is appended by the template rather than substituted in here.
    "placeholder_block": "This section will be available in an upcoming build step.",
    "rich_text_empty": "Empty — add text in the editor.",
    # DOCX only: Word fills a native TOC field when it is updated, and shows
    # this until then. The HTML/PDF TOC is a real list and needs no such hint.
    "toc_update_hint": "Right-click here and choose “Update field” to build the table of contents.",
    # Project overview
    "organization": "Organization",
    "status": "Status",
    "description": "Description",
    "member": "Member",
    "role": "Role",
    # Data sources
    "name": "Name",
    "type": "Type",
    "host_db": "Host / DB",
    "tables": "Tables",
    "no_datasources": "No data sources.",
    # Catalog
    "columns": "Columns",
    "relations": "Relations",
    "total_rows": "Total rows",
    "table_role": "Table role",
    "count": "Count",
    "table": "Table",
    "entity": "Entity",
    "grain": "Grain",
    "freshness": "Freshness",
    "rows": "Rows",
    "doc": "Doc",
    "no_tables_in_scope": "No tables in scope.",
    "column": "Column",
    "data_type": "Type",
    "primary_key_short": "PK",
    "nullable_short": "Null",
    "from": "From",
    "to": "To",
    "validated": "Validated",
    "no_relations_in_scope": "No relations in scope.",
    # Client-provided documentation
    "document": "Document",
    "summary": "Summary",
    "rule": "Rule",
    "applies_to": "Applies to",
    "source": "Source",
    "no_documents_in_scope": "No source documentation has been attached yet.",
    "no_insights_in_scope": "No documented rule has been reviewed and accepted yet.",
    # KPIs
    "kpi": "KPI",
    "formula": "Formula",
    "granularity": "Granularity",
    "no_kpis_in_scope": "No KPIs in scope.",
    # KPI lineage / source documents
    "domain": "Domain",
    "datasource": "Data source",
    "aggregation": "Aggregation",
    "source_column": "Source column",
    "source_excerpt": "Source excerpt",
    "uploaded": "Uploaded",
    "kpis_without_source_document": "KPIs with no source document",
    "no_lineage_in_scope": "No validated KPI has recorded lineage yet.",
    "no_source_documents": "No business document has been uploaded yet.",
    # SQL
    "source_sql": "Source SQL",
    "dialect": "Dialect",
    "query": "Query",
    "no_final_sql": "No query has been finalised yet.",
    # Data quality
    "not_profiled": "Never profiled",
    "empty_tables": "Empty tables",
    "tables_without_primary_key": "Tables with no primary key",
    "mostly_null_columns": "Mostly-null columns",
    "constant_columns": "Constant columns",
    "null_percent": "% null",
    "nothing_flagged": "Profiling flagged nothing on these tables.",
    # Diagrams
    "diagram_not_in_word": "The diagram is a picture in the PDF and HTML exports; Word shows the same graph as a table.",
    "relationships": "Relationships",
    "no_diagram_data": "There is nothing to draw yet.",
    "tables_drawn": "Tables drawn",
    "workflow": "Workflow",
    "nodes": "Nodes",
    "step": "Step",
    "next_steps": "Next",
    "no_workflows": "No agent workflow has been created yet.",
    "diagram_omitted": "Listed without a diagram.",
    # Appendix
    "truncated_chars": "characters omitted — the full export is available from the app",
    "no_appendix_data": "There is no raw export to append yet.",
    # Glossary
    "business_entities": "Business entities",
    "glossary_empty": "Nothing to glossarize yet.",
    # Coverage
    "documented": "Documented",
    "tables_ready": "Tables ready",
    "columns_without_description": "Cols w/o desc",
    "unvalidated_relations": "Unvalidated rel.",
    "missing_grain": "Missing grain",
    "validated_kpis_without_lineage": "Validated KPIs without lineage",
    "more_suffix": "more",
}

_FR = {
    "title.cover": "Couverture",
    "title.toc": "Sommaire",
    "title.rich_text": "Section",
    "title.page_break": "",
    "title.project_overview": "Le projet",
    "title.datasource_overview": "Sources de données",
    "title.catalog_summary": "Synthèse du catalogue",
    "title.catalog_table_list": "Liste des tables",
    "title.catalog_table_detail": "Détail des tables",
    "title.catalog_relations": "Relations",
    "title.catalog_erd": "Diagramme ERD",
    "title.data_quality": "Qualité des données",
    "title.datasource_documents": "Documentation source",
    "title.doc_insights": "Règles métier documentées",
    "title.kpi_catalog": "Catalogue des KPIs",
    "title.kpi_lineage": "Traçabilité des KPIs",
    "title.kpi_source_documents": "Documents sources des KPIs",
    "title.sql_queries": "Requêtes SQL",
    "title.agent_workflows": "Workflows d'agents",
    "title.glossary": "Glossaire",
    "title.coverage_report": "Complétude de la documentation",
    "title.appendix_raw": "Annexes",
    "build_notes": "Notes de génération",
    "placeholder_block": "Cette section sera disponible dans une prochaine étape de build.",
    "rich_text_empty": "Vide — ajoutez du texte dans l'éditeur.",
    "toc_update_hint": "Clic droit ici puis « Mettre à jour les champs » pour générer le sommaire.",
    "organization": "Organisation",
    "status": "Statut",
    "description": "Description",
    "member": "Membre",
    "role": "Rôle",
    "name": "Nom",
    "type": "Type",
    "host_db": "Hôte / BDD",
    "tables": "Tables",
    "no_datasources": "Aucune source de données.",
    "columns": "Colonnes",
    "relations": "Relations",
    "total_rows": "Lignes au total",
    "table_role": "Rôle de la table",
    "count": "Nombre",
    "table": "Table",
    "entity": "Entité",
    "grain": "Grain",
    "freshness": "Fraîcheur",
    "rows": "Lignes",
    "doc": "Doc",
    "no_tables_in_scope": "Aucune table dans le périmètre.",
    "column": "Colonne",
    "data_type": "Type",
    "primary_key_short": "PK",
    "nullable_short": "Null",
    "from": "De",
    "to": "Vers",
    "validated": "Validée",
    "no_relations_in_scope": "Aucune relation dans le périmètre.",
    "document": "Document",
    "summary": "Résumé",
    "rule": "Règle",
    "applies_to": "S'applique à",
    "source": "Source",
    "no_documents_in_scope": "Aucune documentation source n'a encore été rattachée.",
    "no_insights_in_scope": "Aucune règle documentaire n'a encore été relue et acceptée.",
    "kpi": "Indicateur",
    "formula": "Formule",
    "granularity": "Granularité",
    "no_kpis_in_scope": "Aucun indicateur dans le périmètre.",
    "domain": "Domaine",
    "datasource": "Source de données",
    "aggregation": "Agrégation",
    "source_column": "Colonne source",
    "source_excerpt": "Extrait source",
    "uploaded": "Déposé le",
    "kpis_without_source_document": "Indicateurs sans document source",
    "no_lineage_in_scope": "Aucun indicateur validé n'a de lineage enregistré.",
    "no_source_documents": "Aucun document métier n'a encore été déposé.",
    "source_sql": "SQL source",
    "dialect": "Dialecte",
    "query": "Requête",
    "no_final_sql": "Aucune requête n'a encore été finalisée.",
    "not_profiled": "Jamais profilées",
    "empty_tables": "Tables vides",
    "tables_without_primary_key": "Tables sans clé primaire",
    "mostly_null_columns": "Colonnes majoritairement nulles",
    "constant_columns": "Colonnes constantes",
    "null_percent": "% de nulls",
    "nothing_flagged": "Le profiling n'a rien signalé sur ces tables.",
    "diagram_not_in_word": "Le diagramme est une image dans les exports PDF et HTML ; le Word présente le même graphe sous forme de tableau.",
    "relationships": "Relations",
    "no_diagram_data": "Il n'y a rien à dessiner pour l'instant.",
    "tables_drawn": "Tables dessinées",
    "workflow": "Workflow",
    "nodes": "Nœuds",
    "step": "Étape",
    "next_steps": "Suite",
    "no_workflows": "Aucun workflow d'agent n'a encore été créé.",
    "diagram_omitted": "Listé sans diagramme.",
    "truncated_chars": "caractères omis — l'export complet est disponible dans l'application",
    "no_appendix_data": "Aucun export brut à mettre en annexe pour l'instant.",
    "business_entities": "Entités métier",
    "glossary_empty": "Rien à glossariser pour l'instant.",
    "documented": "Documenté",
    "tables_ready": "Tables prêtes",
    "columns_without_description": "Col. sans desc.",
    "unvalidated_relations": "Rel. non validées",
    "missing_grain": "Grain manquant",
    "validated_kpis_without_lineage": "Indicateurs validés sans lineage",
    "more_suffix": "de plus",
}

_BY_LANGUAGE = {"en": _EN, "fr": _FR}

SUPPORTED_LANGUAGES = tuple(_BY_LANGUAGE)


def labels_for(language: str) -> dict:
    """The full label set for `language`, English-backed.

    Always returns every key: a language's own strings layered over English, so
    a key added to a template renders in English in the other language rather
    than as an empty cell. An unknown language falls back to English entirely.
    """
    return {**_EN, **_BY_LANGUAGE.get((language or "").lower(), {})}


def default_title(block_type: str, language: str) -> str:
    """The default title of a block in `language` — what a section renders when
    its own `title` is blank."""
    return labels_for(language).get(f"title.{block_type}", "")
