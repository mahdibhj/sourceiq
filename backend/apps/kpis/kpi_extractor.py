"""KPI Extractor agent — turns a document's already-extracted text into draft
ProjectKpi candidates, grounded in the actual document and deduplicated against
what already exists. See KPI_PROCESSING.md.
"""

import difflib

from apps.catalog.models import DsTable
from apps.llm.client import generate_structured

from .models import DocResource, KpiDomain, ProjectKpi

# How close two KPI names have to be (0-1, difflib ratio) before the extractor
# flags a new candidate as a possible duplicate rather than inserting it clean.
DUPLICATE_SIMILARITY_THRESHOLD = 0.82


def _find_duplicate(name, domain, project):
    # Archived KPIs (KPI_PROCESSING.md) are excluded too — flagging a new
    # candidate as a "possible duplicate" of a KPI the reviewer can no longer
    # see or open would be a dead-end comparison, not a useful one.
    existing = (
        ProjectKpi.objects.filter(project=project, domain=domain)
        .exclude(status=ProjectKpi.Status.REJECTED)
        .exclude(is_archived=True)
    )
    best_match, best_ratio = None, 0.0
    for kpi in existing:
        ratio = difflib.SequenceMatcher(None, name.lower(), kpi.name.lower()).ratio()
        if ratio > best_ratio:
            best_match, best_ratio = kpi, ratio
    return best_match if best_ratio >= DUPLICATE_SIMILARITY_THRESHOLD else None


def _ready_tables_summary(project):
    ready = DsTable.objects.filter(
        datasource__project=project, documentation_status=DsTable.DocumentationStatus.READY
    )
    lines = [
        f"- {t.schema_name}.{t.table_name}: {t.business_entity or '(no business entity set)'} "
        f"— {t.grain or '(no grain set)'}"
        for t in ready
    ]
    return "\n".join(lines) if lines else "(no tables documented as ready yet in this project)"


def _client_documentation(project):
    """Metric definitions the client already wrote down in *datasource*
    documentation (DATASOURCE_KNOWLEDGE.md). Different source from the
    business document being extracted: a data dictionary that says "net revenue
    excludes credit notes" is exactly the context that stops a KPI candidate
    from being extracted at the wrong definition."""
    from apps.knowledge.context import insights_block
    from apps.knowledge.models import DocInsight, UsageTag

    block = insights_block(
        project=project,
        usage_tag=UsageTag.KPI,
        kinds=[DocInsight.Kind.KPI_DEFINITION, DocInsight.Kind.CALCULATION, DocInsight.Kind.BUSINESS_RULE],
        max_items=10,
        max_chars=2000,
    )
    return f"\n{block}\n" if block else ""


def extract_kpis(doc_resource, provider=None, triggered_by=None):
    if doc_resource.extraction_status != DocResource.ExtractionStatus.DONE or not doc_resource.extracted_text:
        raise ValueError("This document's text hasn't been successfully extracted yet.")

    domains = list(KpiDomain.objects.all())
    domains_by_code = {d.code: d for d in domains}
    domain_codes = list(domains_by_code.keys())
    if not domain_codes:
        raise ValueError("No KPI domains exist yet — nothing for the extractor to classify candidates into.")

    prompt = f"""You are a business analyst assistant. Extract candidate KPIs (Key Performance Indicators) from the document text below. Only extract KPIs the document actually states — never invent one it doesn't mention.

Document text:
{doc_resource.extracted_text}

Available KPI domains (classify each candidate into exactly one of these — never invent a new one): {", ".join(domain_codes)}

Tables already documented as ready in this project (for grounding — a good KPI candidate should plausibly be representable against this kind of data, though you are not selecting columns yet, that happens later):
{_ready_tables_summary(doc_resource.project)}
{_client_documentation(doc_resource.project)}
Guidelines:
- Prefer several narrow, precisely-named KPIs over one vague, broad one — narrow-and-wrong is a quick reject for a reviewer, broad-and-vague wastes their time figuring out what it even means.
- Write "description" and "formula" in plain business language, not SQL or code — e.g. "Gross Margin % = (Revenue - Cost of Goods Sold) / Revenue", never a technical expression.
- "source_excerpt" must be a short (1-2 sentence) VERBATIM quote copied from the document text above that justifies this specific candidate — do not paraphrase it, copy it exactly.
- "granularity" is the time period or grain the KPI is tracked at (e.g. "Monthly", "Per order", "Quarterly") if the document states or implies one, otherwise null.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "kpis": [
    {{
      "name": "<short, precise KPI name>",
      "description": "<1-3 sentence plain-language description>",
      "formula": "<plain-language formula, or null if the document doesn't state one>",
      "granularity": "<time period/grain, or null>",
      "domain": "<one of: {", ".join(domain_codes)}>",
      "source_excerpt": "<verbatim 1-2 sentence quote from the document text above>"
    }}
  ]
}}"""

    result = generate_structured(
        project=doc_resource.project,
        task_name="extract_kpis",
        prompt=prompt,
        provider=provider,
        scope_type="document",
        scope_id=doc_resource.id,
        triggered_by=triggered_by,
    )

    created = []
    for candidate in result.get("kpis", []):
        domain = domains_by_code.get(candidate.get("domain"))
        name = str(candidate.get("name", "")).strip()
        if not domain or not name:
            continue  # guardrail: drop candidates with an invalid domain or empty name rather than crash

        duplicate = _find_duplicate(name, domain, doc_resource.project)
        kpi = ProjectKpi.objects.create(
            project=doc_resource.project,
            domain=domain,
            doc_resource=doc_resource,
            name=name,
            description=str(candidate.get("description", "")).strip(),
            formula=candidate.get("formula") or None,
            granularity=candidate.get("granularity") or None,
            source_excerpt=str(candidate.get("source_excerpt", "")).strip(),
            status=ProjectKpi.Status.DRAFT,
            duplicate_of=duplicate,
            created_by=triggered_by or doc_resource.uploaded_by,
        )
        created.append(kpi)
    return created
