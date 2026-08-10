"""Appendix block (spec §3): appendix_raw.

The machine-readable export the platform already produces, carried into the
document as an appendix so an auditor can check the narrative against the raw
data without asking for a second file:

* ``catalog`` — the JSON of `catalog.services.build_catalog_export`, the exact
  payload the Catalog export endpoint serves, one entry per datasource.

It is **reused, never re-implemented**: an appendix that computed its own
version of an export would be a second source of truth, and the first thing to
drift.

Size is the real design constraint. A full catalog JSON is easily hundreds of
kilobytes, which is fine as a download and absurd inside a PDF, so each dataset
is capped and what was cut is stated — in the block itself and as a build note.
"""

from __future__ import annotations

import json

from apps.catalog.services import build_catalog_export
from apps.datasources.models import DataSource

from .registry import register

# Characters per dataset. Roughly 6-8 PDF pages of monospace — enough to audit a
# small catalogue in place, small enough not to bloat every export.
DATASET_CHAR_CAP = 20_000
DEFAULT_DATASETS = ("catalog",)
CATALOG_GROUPS = ("ds", "tables", "columns", "relations")


def _clip(content: str, cap: int):
    if len(content) <= cap:
        return content, 0
    return content[:cap], len(content) - cap


@register("appendix_raw")
def appendix_raw(section, ctx):
    config = section.config or {}
    requested = config.get("datasets") or DEFAULT_DATASETS
    cap = config.get("limit") or DATASET_CHAR_CAP
    ds_ids = ctx.scope(section, "datasource_ids")

    datasets = []

    if "catalog" in requested:
        datasources = DataSource.objects.filter(project=ctx.project).select_related("db_type").order_by("name")
        if ds_ids:
            datasources = datasources.filter(id__in=ds_ids)
        for datasource in datasources:
            # The datasource serializer keeps `password` write-only, so the
            # credential cannot reach this payload — asserted by a test, not
            # assumed.
            payload = build_catalog_export(datasource, CATALOG_GROUPS)
            content = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
            clipped, cut = _clip(content, cap)
            datasets.append(
                {
                    "name": f"catalog — {datasource.name}",
                    "format": "json",
                    "full_length": len(content),
                    "truncated": cut,
                    "content": clipped,
                }
            )

    truncated = [dataset["name"] for dataset in datasets if dataset["truncated"]]
    if truncated:
        ctx.note(
            f"appendix_raw: {len(truncated)} dataset(s) were truncated to {cap} characters "
            f"({', '.join(truncated)}); the full export is available from the app."
        )

    return {"data": {"datasets": datasets}, "status": "ok" if datasets else "empty"}
