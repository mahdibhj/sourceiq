"""Document Analyst agent — turns a document's sections into typed, classified,
catalog-anchored DocInsight rows. Step C of DATASOURCE_KNOWLEDGE.md; the
seventh agent of the pipeline described in DATASOURCE_DOC_AGENTS.md.

It writes nothing into `catalog`. Everything it produces is a draft insight
that feeds *other* agents' prompts (§7), and those agents' output still goes
through the same accept-into-`description` review it always did. Draft, never
decide, one layer earlier than usual.

Three guardrails do the real work, and none of them is a prompt instruction:

1. **Quote verification** — an insight whose `evidence` isn't actually in the
   section text is dropped. A fabricated quote is the cheapest possible
   signal that the statement around it was fabricated too.
2. **Identifier resolution in Python** (`resolution.py`) — the model proposes a
   name, the code resolves it. It cannot write a foreign key.
3. **Confidence capping** — an unresolved target is capped server-side, not
   asked for politely in the prompt.
"""

import json
import re

from apps.llm.client import generate_structured

from .models import DocInsight, DocSection, DsDocument, UsageTag
from .resolution import CatalogIndex

# Sections per LLM call. They're ~2000 chars each, so a batch of 4 is a
# comfortably-sized prompt; batching at all is what keeps a 40-section PDF from
# becoming 40 round trips.
SECTIONS_PER_CALL = 4

# Beyond this, we stop persisting insights for one document. A 400-row data
# dictionary can otherwise produce a wall of near-identical rows nobody will
# ever review. Truncation is reported, never silent (see `analyze_document`).
MAX_INSIGHTS_PER_DOCUMENT = 150

# An unresolved target means we couldn't confirm what the insight is about.
# Capped here rather than trusted from the model's own self-report — same
# posture as the Relationship Interpreter's hard cap.
UNRESOLVED_CONFIDENCE_CAP = 0.5

_KINDS = [choice[0] for choice in DocInsight.Kind.choices]
_TAGS = [choice[0] for choice in UsageTag.choices]

_TAG_GUIDE = """Tag meanings (choose every tag that genuinely applies, or [] if none do):
- catalog_doc: what a table or column means, what it holds, what one row represents
- relationships: how tables link together, join keys, cardinalities
- kpi: business indicator definitions, targets, how a metric is calculated
- sql_dev: rules for querying correctly — mandatory filters, status codes, gotchas
- deliverable: context worth publishing in a client-facing document (glossary, scope, constraints)
- other: classified, but of no use to any of the above"""

_KIND_GUIDE = """Insight kinds:
- glossary: a business term is defined
- business_rule: a rule the business applies to this data
- join_rule: how two tables relate
- grain: what one row of a table represents
- calculation: how a value is computed
- constraint: a guaranteed property (uniqueness, mandatory value, allowed range)
- quality_caveat: a known data problem or limitation
- naming_convention: a naming/coding pattern used across the schema
- kpi_definition: the definition of an indicator
- ingestion_rule: how/when data is loaded or refreshed
- other: none of the above"""


def _normalize(text):
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _sections_block(sections):
    parts = []
    for section in sections:
        # "id=N" on its own line rather than "SECTION N — <heading>": with the
        # heading on the same line, models echo the whole header back as
        # `section_id` instead of the number (seen for real against gpt-5).
        header = f"### SECTION id={section.id}"
        if section.heading:
            header += f"\nHeading: {section.heading}"
        parts.append(f"{header}\n{section.text}")
    return "\n\n".join(parts)


def _resolve_section(raw_id, sections_by_id, batch):
    """Maps whatever the model put in `section_id` back to a real section.

    Tolerant on purpose: an insight lost because the model echoed a label
    instead of an integer is a *silent* drop of good content, which is exactly
    what this module refuses to do elsewhere. Being strict here buys nothing —
    the evidence check below is what actually validates the insight.
    """
    if isinstance(raw_id, bool):
        return None
    if isinstance(raw_id, int):
        return sections_by_id.get(raw_id)
    if isinstance(raw_id, str):
        for candidate in re.findall(r"\d+", raw_id):
            section = sections_by_id.get(int(candidate))
            if section:
                return section
    # Nothing usable, but a single-section batch leaves no ambiguity about
    # where the insight came from.
    if len(batch) == 1:
        return batch[0]
    return None


def _tables_block(datasource):
    tables = datasource.tables.order_by("schema_name", "table_name")
    lines = [f"- {t.schema_name}.{t.table_name}" for t in tables[:300]]
    if not lines:
        return "(no tables introspected yet — leave every target empty)"
    return "\n".join(lines)


def _clean_tags(raw):
    if not isinstance(raw, list):
        return []
    return [tag for tag in raw if tag in _TAGS]


def _build_prompt(document, sections):
    return f"""You are a data documentation analyst. Below are sections of documentation written by a client about their own database. Extract the facts that a data engineer would need, and classify them.

Database tables that actually exist in this datasource (use these exact names when naming a target — never invent one):
{_tables_block(document.datasource)}

{_KIND_GUIDE}

{_TAG_GUIDE}

Rules:
- Extract only what the text actually states. Never infer a fact the document doesn't contain.
- `evidence` must be an EXACT, VERBATIM quote copied from the section — not a paraphrase. An insight whose quote cannot be found in the source text is discarded.
- `statement` is your own concise rewriting of the fact (1-3 sentences), written so it can be read on its own, out of context. **Write it in the same language as the section text** — these statements are published as-is in client deliverables, next to their original quote.
- Skip anything already obvious from the schema itself (that a column named `id` is an identifier). Prefer what a reader could NOT guess without this document.
- `target` names the table or column the insight is about, as `TABLE` or `TABLE.COLUMN`, using the exact names listed above. Leave it as "" when the insight isn't about one specific table.
- `confidence` (0-1) is how certain you are that the document really states this.

Sections:
{_sections_block(sections)}

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{
  "sections": [
    {{"section_id": <the integer N from "SECTION id=N" above, not the heading>, "usage_tags": [{json.dumps(_TAGS)[1:-1]}]}}
  ],
  "insights": [
    {{
      "section_id": <the integer N from "SECTION id=N" above, not the heading>,
      "kind": "<one of: {", ".join(_KINDS)}>",
      "statement": "<the fact, 1-3 sentences>",
      "evidence": "<exact verbatim quote from that section>",
      "usage_tags": ["<tags that apply>"],
      "target": "<TABLE or TABLE.COLUMN, or empty string>",
      "confidence": <0-1>
    }}
  ]
}}"""


def _analyze_batch(document, sections, index, provider=None, triggered_by=None):
    """Returns (insight objects, section-tag updates). Nothing is saved here."""
    sections_by_id = {s.id: s for s in sections}
    result = generate_structured(
        project=document.datasource.project,
        task_name="analyze_document",
        prompt=_build_prompt(document, sections),
        provider=provider,
        temperature=0.1,
        scope_type="ds_document",
        scope_id=document.id,
        triggered_by=triggered_by,
    )

    section_tags = {}
    for entry in result.get("sections", []) or []:
        section = _resolve_section(entry.get("section_id"), sections_by_id, sections)
        if section:
            section_tags[section.id] = _clean_tags(entry.get("usage_tags"))

    insights = []
    for raw in result.get("insights", []) or []:
        statement = (raw.get("statement") or "").strip()
        if not statement:
            continue

        section = _resolve_section(raw.get("section_id"), sections_by_id, sections)
        evidence = (raw.get("evidence") or "").strip()
        # Guardrail 1: the quote has to exist in the text it claims to come
        # from. Whitespace-normalized, since a model reflowing a line break is
        # not the same thing as inventing a sentence.
        if section is None or not evidence or _normalize(evidence) not in _normalize(section.text):
            continue

        kind = raw.get("kind") if raw.get("kind") in _KINDS else DocInsight.Kind.OTHER
        proposed = (raw.get("target") or "").strip()
        ds_table, ds_column = index.resolve(proposed)

        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = max(0.0, min(1.0, confidence))
        # Guardrail 3.
        if proposed and ds_table is None:
            confidence = min(confidence, UNRESOLVED_CONFIDENCE_CAP)

        insights.append(
            DocInsight(
                document=document,
                section=section,
                kind=kind,
                statement=statement,
                evidence=evidence,
                usage_tags=_clean_tags(raw.get("usage_tags")),
                ds_table=ds_table,
                ds_column=ds_column,
                proposed_target=proposed[:255],
                confidence=confidence,
            )
        )
    return insights, section_tags


def _summarize(document, provider=None, triggered_by=None):
    """Roll-up pass: a short description of what this document is, written from
    the insights already extracted rather than from the raw text again."""
    statements = list(document.insights.values_list("statement", flat=True)[:40])
    if not statements:
        return "", ""

    bullets = "\n".join(f"- {s}" for s in statements)
    prompt = f"""Below are the facts extracted from a documentation file titled "{document.title}", describing a client's database.

{bullets}

Write a short summary (2-4 sentences) of what this document covers and what it is useful for. Write it in the same language the facts are written in.

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{"summary": "<2-4 sentences>", "language": "<ISO 639-1 code, e.g. fr or en>"}}"""

    result = generate_structured(
        project=document.datasource.project,
        task_name="summarize_document",
        prompt=prompt,
        provider=provider,
        temperature=0.3,
        scope_type="ds_document",
        scope_id=document.id,
        triggered_by=triggered_by,
    )
    return (result.get("summary") or "").strip(), (result.get("language") or "")[:10]


def analyze_document(document, provider=None, triggered_by=None):
    """Runs the analyst over every section of an already-ingested document.

    Human decisions survive a re-run: only `draft` insights are cleared, so
    accepting or rejecting something isn't undone by clicking "reanalyze".
    """
    sections = list(document.sections.order_by("order"))
    if not sections:
        document.analysis_status = DsDocument.AnalysisStatus.FAILED
        document.analysis_error = "This document has no sections to analyze — ingestion may not have run yet."
        document.save(update_fields=["analysis_status", "analysis_error", "updated_at"])
        return document

    document.analysis_status = DsDocument.AnalysisStatus.ANALYZING
    document.analysis_error = ""
    document.save(update_fields=["analysis_status", "analysis_error", "updated_at"])

    index = CatalogIndex(document.datasource)
    kept_count = document.insights.exclude(status=DocInsight.Status.DRAFT).count()
    document.insights.filter(status=DocInsight.Status.DRAFT).delete()

    all_tags = set()
    truncated = False
    created_total = 0

    try:
        for start in range(0, len(sections), SECTIONS_PER_CALL):
            batch = sections[start : start + SECTIONS_PER_CALL]
            insights, section_tags = _analyze_batch(
                document, batch, index, provider=provider, triggered_by=triggered_by
            )

            remaining = MAX_INSIGHTS_PER_DOCUMENT - (created_total + kept_count)
            if remaining <= 0:
                truncated = True
                break
            if len(insights) > remaining:
                insights = insights[:remaining]
                truncated = True

            DocInsight.objects.bulk_create(insights)
            created_total += len(insights)

            for section in batch:
                if section.id in section_tags:
                    section.usage_tags = section_tags[section.id]
                    all_tags.update(section.usage_tags)
            DocSection.objects.bulk_update(
                [s for s in batch if s.id in section_tags], ["usage_tags"]
            )

            if truncated:
                break

        summary, language = _summarize(document, provider=provider, triggered_by=triggered_by)
    except Exception as exc:
        document.analysis_status = DsDocument.AnalysisStatus.FAILED
        document.analysis_error = str(exc)
        document.save(update_fields=["analysis_status", "analysis_error", "updated_at"])
        return document

    # Insight tags matter more than section tags for the document roll-up: a
    # section can be mostly prose with one useful rule in it, and that rule is
    # what makes the document worth showing to a given agent.
    for tags in document.insights.values_list("usage_tags", flat=True):
        all_tags.update(tags or [])

    document.usage_tags = [tag for tag in _TAGS if tag in all_tags]
    if summary:
        document.summary = summary
    if language and not document.language:
        document.language = language
    document.analysis_status = DsDocument.AnalysisStatus.ANALYZED
    document.analysis_error = (
        f"Stopped after {MAX_INSIGHTS_PER_DOCUMENT} insights — this document is unusually dense, "
        "later sections were not fully extracted."
        if truncated
        else ""
    )
    document.save()
    return document
