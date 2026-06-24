"""Data Quality & Integrity — findings derived from what profiling and
introspection already stored.

This module runs no query against a datasource: it reads the catalog
(`DsTable.row_count`, `DsColumn.profiling_stats`, keys) and nothing else, so
calling it is free and can never load a source system. A table that was never
profiled has `row_count = None` and is reported as *not profiled* rather than
counted as clean — absence of evidence is not a clean bill of health.

Two consumers share it: the Quality & Integrity API (`ProjectQualityView`)
and the documentation block `data_quality`. Findings are returned uncapped and
carry ids so a screen can link to the table; capping is the caller's choice.
"""

from dataclasses import dataclass, field

from .models import DsTable

# A column is "mostly null" past this share of its table's rows. Not a verdict —
# a pointer at what to look at.
HIGH_NULL_RATIO = 0.5


@dataclass
class QualityReport:
    table_count: int = 0
    not_profiled: list = field(default_factory=list)
    empty_tables: list = field(default_factory=list)
    without_primary_key: list = field(default_factory=list)
    mostly_null: list = field(default_factory=list)
    constant_columns: list = field(default_factory=list)

    @property
    def profiled_count(self):
        return self.table_count - len(self.not_profiled)

    def as_dict(self):
        return {
            "table_count": self.table_count,
            "profiled_count": self.profiled_count,
            "not_profiled": self.not_profiled,
            "empty_tables": self.empty_tables,
            "without_primary_key": self.without_primary_key,
            "mostly_null": self.mostly_null,
            "constant_columns": self.constant_columns,
        }


def project_tables(project, datasource_ids=None):
    """The tables of `project`, optionally narrowed to some datasources, in a
    stable reading order (datasource, schema, table)."""
    qs = DsTable.objects.filter(datasource__project=project)
    if datasource_ids:
        qs = qs.filter(datasource_id__in=datasource_ids)
    return qs.select_related("datasource").order_by("datasource__name", "schema_name", "table_name")


def _table_ref(table):
    return {
        "table_id": table.id,
        "datasource_id": table.datasource_id,
        "datasource": table.datasource.name,
        "table": f"{table.schema_name}.{table.table_name}",
    }


def assess_quality(tables):
    """Builds a `QualityReport` from a queryset (or list) of `DsTable`.

    Checks:
    - never profiled (no row count);
    - empty (profiled, zero rows);
    - no primary key declared on a table that has columns;
    - mostly-null columns (null share >= HIGH_NULL_RATIO), worst first;
    - constant columns (a single distinct value over a non-empty table).
    """
    if hasattr(tables, "prefetch_related"):
        tables = tables.prefetch_related("columns")
    tables = list(tables)
    report = QualityReport(table_count=len(tables))

    for table in tables:
        ref = _table_ref(table)
        if table.row_count is None:
            report.not_profiled.append(ref)
        elif table.row_count == 0:
            report.empty_tables.append(ref)

        columns = list(table.columns.all())
        if columns and not any(column.is_primary_key for column in columns):
            report.without_primary_key.append(ref)

        for column in columns:
            stats = column.profiling_stats if isinstance(column.profiling_stats, dict) else {}
            column_ref = {**ref, "column_id": column.id, "column": column.name}
            null_count = stats.get("null_count")
            if null_count is not None and table.row_count:
                ratio = null_count / table.row_count
                if ratio >= HIGH_NULL_RATIO:
                    report.mostly_null.append({**column_ref, "null_percent": round(ratio * 100)})
            if stats.get("distinct_count") == 1 and table.row_count:
                report.constant_columns.append(column_ref)

    report.mostly_null.sort(key=lambda row: row["null_percent"], reverse=True)
    return report
