"""Relationship Interpreter agent — classifies what a detected TableRelation
*means* in dimensional-modeling terms (fact-to-dimension, dimension hierarchy,
lookup, or self-referencing), instead of leaving every relation an
unclassified raw FK pair. See DATASOURCE_DOC_AGENTS.md §2.

Runs automatically right after relation detection (introspection) or CSV
import (apps/catalog/tasks.py, apps/catalog/views.py) — no standalone
trigger/button, per CATALOG_APP.md. Ordered after the Schema Narrator in
the pipeline (DATASOURCE_DOC_AGENTS.md §2): more reliable once it already
knows which side is transactional and which is reference data, but degrades
gracefully (low confidence, never blocks) when that isn't documented yet.
"""

from django.db.models import Q

from apps.llm.client import generate_structured

from .models import DsTable, TableRelation

_ROLES = {choice[0] for choice in TableRelation.RelationshipRole.choices}

# Guardrail (DATASOURCE_DOC_AGENTS.md §2): if table_role isn't documented on
# either side, the agent still runs but its confidence is hard-capped here —
# not just asked nicely in the prompt to "keep it low".
_UNDOCUMENTED_CONFIDENCE_CAP = 0.4


def _table_facts(ds_table):
    entity = ds_table.business_entity or "(not documented)"
    return f"{ds_table.schema_name}.{ds_table.table_name} (table_role={ds_table.table_role}, business_entity={entity})"


def _column_facts(column):
    description = column.description or column.ai_description
    return column.name + (f" — {description}" if description else "")


def _client_documentation(ds_table, related_tables):
    """Join rules the client wrote down (DATASOURCE_KNOWLEDGE.md). Local
    import: `apps.knowledge` sits after `catalog` in the app dependency order,
    same rule as apps/llm/scope_resolver.py."""
    from apps.knowledge.context import insights_block
    from apps.knowledge.models import DocInsight, UsageTag

    block = insights_block(
        datasource=ds_table.datasource,
        usage_tag=UsageTag.RELATIONSHIPS,
        tables=related_tables,
        kinds=[DocInsight.Kind.JOIN_RULE, DocInsight.Kind.GRAIN, DocInsight.Kind.CONSTRAINT],
        max_items=10,
        max_chars=2000,
    )
    return f"\n{block}\n" if block else ""


def interpret_relations(ds_table, provider=None, triggered_by=None, force=False):
    """Classifies every TableRelation touching `ds_table` on either side.
    Idempotent by default: skips relations that already have a real
    classification (relationship_role != unknown) unless force=True — this is
    what makes it safe to call once per table on both ends of a shared
    relation without double-classifying it or clobbering a human's manual
    edit on a later re-introspection."""
    relations = TableRelation.objects.filter(
        Q(from_column__ds_table=ds_table) | Q(to_column__ds_table=ds_table)
    ).select_related("from_column__ds_table", "to_column__ds_table")
    if not force:
        relations = relations.filter(relationship_role=TableRelation.RelationshipRole.UNKNOWN)
    relations = list(relations)
    if not relations:
        return []

    project = ds_table.datasource.project
    # DsTable.documentation_status is only recomputed on DsTable.save() (see
    # DsTable.save() / readiness.py's relations_acknowledged) — classifying a
    # relation here doesn't touch DsTable at all, so without this, a table
    # that read as `ready` before classification would keep reading `ready`
    # after, even though an unvalidated real classification now exists and
    # readiness.py says that should drop it back to `draft` pending review.
    affected_tables = {}

    self_referencing, to_classify = [], []
    for relation in relations:
        affected_tables[relation.from_column.ds_table_id] = relation.from_column.ds_table
        affected_tables[relation.to_column.ds_table_id] = relation.to_column.ds_table
        if relation.from_column.ds_table_id == relation.to_column.ds_table_id:
            self_referencing.append(relation)
        else:
            to_classify.append(relation)

    # Structural guardrail, not a prompt instruction: a self-referencing FK is
    # a fact about the schema, never a judgment call — the model is never
    # even asked about these.
    for relation in self_referencing:
        relation.relationship_role = TableRelation.RelationshipRole.SELF_REFERENCING
        relation.confidence = 1.0
        relation.save(update_fields=["relationship_role", "confidence"])

    if not to_classify:
        for table in affected_tables.values():
            table.save()
        return self_referencing

    lines = []
    documented_by_id = {}
    for relation in to_classify:
        from_table, to_table = relation.from_column.ds_table, relation.to_column.ds_table
        documented = (
            from_table.table_role != DsTable.TableRole.UNKNOWN and to_table.table_role != DsTable.TableRole.UNKNOWN
        )
        documented_by_id[relation.id] = documented
        caveat = "" if documented else " (table_role undocumented on one or both sides — classify conservatively)"
        lines.append(
            f"- id={relation.id}: {_table_facts(from_table)}.{_column_facts(relation.from_column)} -> "
            f"{_table_facts(to_table)}.{_column_facts(relation.to_column)}{caveat}"
        )

    prompt = f"""You are a data modeling expert. Classify what each detected foreign-key relationship below actually means. Use only the real facts given below — never invent a table, column, or relationship not listed here.

Relationships to classify:
{chr(10).join(lines)}
{_client_documentation(ds_table, {r.from_column.ds_table for r in to_classify} | {r.to_column.ds_table for r in to_classify})}
What each classification means:
- fact_to_dimension: a transactional/event-log row pointing at a reference/dimension row (e.g. an order pointing at a customer).
- dimension_hierarchy: one reference table pointing at another reference table, forming a hierarchy (e.g. a product pointing at its category).
- lookup: a simple reference/enum-style lookup that isn't part of a fact/dimension hierarchy.

(Never assign self_referencing yourself — that's applied structurally, not something you're asked to judge.)

Respond with ONLY a JSON object, no markdown code fences, no commentary, in exactly this shape:
{{"relations": [{{"id": <id>, "relationship_role": "<fact_to_dimension|dimension_hierarchy|lookup>", "confidence": <0.0 to 1.0>}}]}}"""

    result = generate_structured(
        project=project,
        task_name="interpret_relations",
        prompt=prompt,
        provider=provider,
        scope_type="table",
        scope_id=ds_table.id,
        triggered_by=triggered_by,
    )

    by_id = {relation.id: relation for relation in to_classify}
    updated = []
    for entry in result.get("relations", []):
        relation = by_id.get(entry.get("id"))
        if not relation:
            continue  # guardrail: never trust an id the model wasn't actually given
        role = entry.get("relationship_role")
        if role not in _ROLES or role == TableRelation.RelationshipRole.SELF_REFERENCING:
            continue  # guardrail: the model never gets to claim self_referencing — that's structural, not its call
        try:
            confidence = max(0.0, min(1.0, float(entry.get("confidence"))))
        except (TypeError, ValueError):
            confidence = None
        if confidence is not None and not documented_by_id.get(relation.id, True):
            confidence = min(confidence, _UNDOCUMENTED_CONFIDENCE_CAP)

        relation.relationship_role = role
        relation.confidence = confidence
        relation.save(update_fields=["relationship_role", "confidence"])
        updated.append(relation)

    for table in affected_tables.values():
        table.save()

    return self_referencing + updated
