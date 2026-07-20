"""The one place client documentation enters an agent's prompt.

Every consumer (Schema Narrator, Relationship Interpreter, Lineage Mapper,
SQL Dev — DATASOURCE_KNOWLEDGE.md) calls `insights_block`
and concatenates what it returns. Centralized on purpose: the character budget,
the UNVERIFIED labelling, the provenance line and the precedence rule are the
kind of details that would drift within a week across five copies.

Two invariants worth stating outright:

- **Empty in, empty out.** A datasource with no documentation returns "", so
  the five agents' prompts are byte-identical to what they were before this
  module existed. That's what makes the injection safe to add everywhere at
  once, and it's covered by a test.
- **The structural facts win.** The header tells the model that types, keys and
  profiling beat anything a document claims, and to surface contradictions
  rather than silently resolving them. Client documentation is often years
  older than the schema it describes.
"""

import re

from django.db.models import Q

from .models import DocInsight

DEFAULT_MAX_ITEMS = 12
DEFAULT_MAX_CHARS = 3000

HEADER = (
    "Documentation provided by the client about this database. Where it contradicts the "
    "structural facts above (types, keys, profiling, real rows), the structural facts win — "
    "say so in your answer rather than silently choosing one.\n"
    "Lines marked UNVERIFIED have not been reviewed by a human yet; weigh them accordingly."
)


def _normalize(text):
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _sort_key(insight, table_ids, column_ids):
    # Specific beats general, reviewed beats unreviewed, confident beats not.
    specificity = 0
    if insight.ds_column_id and insight.ds_column_id in column_ids:
        specificity = 2
    elif insight.ds_table_id and insight.ds_table_id in table_ids:
        specificity = 1
    reviewed = 1 if insight.status == DocInsight.Status.ACCEPTED else 0
    return (-specificity, -reviewed, -insight.confidence, insight.id)


def _format(insight):
    label = insight.get_kind_display().lower()
    verified = "validated" if insight.status == DocInsight.Status.ACCEPTED else "UNVERIFIED"
    source = insight.document.title
    if insight.section and insight.section.page_ref:
        source = f"{source}, {insight.section.page_ref}"
    target = ""
    if insight.ds_column_id:
        target = f"{insight.ds_column.ds_table.table_name}.{insight.ds_column.name} — "
    elif insight.ds_table_id:
        target = f"{insight.ds_table.table_name} — "
    return f"- [{label}] {target}{insight.statement.strip()} (source: {source} — {verified})"


def select_insights(
    *,
    datasource=None,
    project=None,
    usage_tag=None,
    tables=None,
    columns=None,
    kinds=None,
    max_items=DEFAULT_MAX_ITEMS,
    include_general=True,
):
    """The selection half of `insights_block`, exposed separately so callers
    that want to *count* what would be injected (the SQL Dev worksheet's
    "N documented rules applied" badge) don't have to parse a text block.

    Scope by `datasource` (most agents) or by `project` (e.g. Lineage Mapper,
    which reasons across every datasource at once). Exactly
    one of the two is expected.
    """
    if (datasource is None) == (project is None):
        raise ValueError("Pass exactly one of `datasource` or `project`.")

    table_ids = {t.id if hasattr(t, "id") else t for t in (tables or [])}
    column_ids = {c.id if hasattr(c, "id") else c for c in (columns or [])}

    # Unreviewed insights are allowed per-datasource, so the check has to be a
    # join condition rather than a Python branch: a project-scoped call can
    # legitimately span one datasource that allows drafts and one that doesn't.
    allowed = Q(status=DocInsight.Status.ACCEPTED) | Q(
        status=DocInsight.Status.DRAFT, document__datasource__use_unreviewed_insights=True
    )
    scope_filter = (
        Q(document__datasource=datasource) if datasource is not None else Q(document__datasource__project=project)
    )

    queryset = DocInsight.objects.filter(scope_filter & allowed).select_related(
        "document", "section", "ds_table", "ds_column__ds_table"
    )

    if usage_tag:
        queryset = queryset.filter(usage_tags__contains=[usage_tag])
    if kinds:
        queryset = queryset.filter(kind__in=list(kinds))

    # No tables/columns named means "everything in scope is relevant" (the KPI
    # Extractor, which reasons over a whole project). Naming them narrows to
    # those tables *plus* the datasource-wide insights — "every amount is
    # stored excluding tax" applies whatever table you're looking at.
    # "General" means the model stated no target at all — a fact about the
    # datasource as a whole. An insight that *named* a target we couldn't
    # resolve is not general: it's about something specific we failed to find
    # (a table nobody introspected, a typo), and injecting it into every
    # table's prompt would spread one unresolved claim across the whole
    # catalog. It stays visible in the review UI either way.
    is_general = Q(ds_table__isnull=True, ds_column__isnull=True, proposed_target="")

    if table_ids or column_ids:
        scope = Q()
        if table_ids:
            scope |= Q(ds_table_id__in=table_ids) | Q(ds_column__ds_table_id__in=table_ids)
        if column_ids:
            scope |= Q(ds_column_id__in=column_ids)
        if include_general:
            scope |= is_general
        queryset = queryset.filter(scope)
    elif include_general:
        queryset = queryset.filter(Q(ds_table__isnull=False) | Q(ds_column__isnull=False) | is_general)
    else:
        queryset = queryset.filter(Q(ds_table__isnull=False) | Q(ds_column__isnull=False))

    # Over-fetch, then rank and dedupe in Python: the ordering is a composite
    # of specificity/review-state/confidence that SQL would express badly.
    candidates = list(queryset[: max(max_items * 5, 50)])
    candidates.sort(key=lambda i: _sort_key(i, table_ids, column_ids))

    selected = []
    seen = set()
    for insight in candidates:
        # The same fact stated in two documents should reach the prompt once.
        # Both rows keep their own trace in the UI; only the prompt dedupes.
        key = (insight.kind, insight.ds_table_id, _normalize(insight.statement))
        if key in seen:
            continue
        seen.add(key)
        selected.append(insight)
        if len(selected) >= max_items:
            break
    return selected


def insights_block(
    *,
    datasource=None,
    project=None,
    usage_tag=None,
    tables=None,
    columns=None,
    kinds=None,
    max_items=DEFAULT_MAX_ITEMS,
    max_chars=DEFAULT_MAX_CHARS,
    include_general=True,
):
    """Returns a prompt-ready text block, or "" when there's nothing to say."""
    selected = select_insights(
        datasource=datasource,
        project=project,
        usage_tag=usage_tag,
        tables=tables,
        columns=columns,
        kinds=kinds,
        max_items=max_items,
        include_general=include_general,
    )
    return render_insights(selected, max_chars=max_chars)


def render_insights(insights, max_chars=DEFAULT_MAX_CHARS):
    """Formats an already-selected list into the prompt block. Split out from
    `insights_block` so a caller that selected its own insights (the SQL Dev
    worksheet, which also counts them for its badge) renders them through the
    same budget and labelling rather than a second copy of this loop."""
    lines = []
    used = 0
    for insight in insights:
        line = _format(insight)
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1

    if not lines:
        return ""
    return f"{HEADER}\n" + "\n".join(lines)
