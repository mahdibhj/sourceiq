"""Matching a datasource against an origin system, and importing its docs.

**Matching is exact on `schema_name` + `table_name` (+ column `name`)**, chosen
deliberately: it never claims a match it isn't sure of. The cost is that an
install sitting in a differently-named schema matches nothing at all — which is
precisely why `match_report` diagnoses that case by name instead of only
reporting a low percentage. "0% matched" is useless; "your 41 tables exist in the
reference under schema `dbo`, not `SBODEMO`" is actionable.

**Imported text lands in `ai_description`**, never in `description`. That is the
catalogue's existing rule (CATALOG_APP.md): a human's own words are never
silently overwritten, and an imported description is a suggestion the human
accepts exactly like an AI-drafted one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.catalog.models import DsColumn, DsTable

# Below this share of the datasource's tables, the assignment is probably wrong
# and the user is told so. Not a block — a client with many custom tables can
# legitimately sit low, and only they can judge.
LOW_MATCH_THRESHOLD = 0.30


@dataclass
class MatchReport:
    datasource_tables: int = 0
    reference_tables: int = 0
    matched_tables: int = 0
    matched_columns: int = 0
    datasource_columns: int = 0
    # Target tables whose name exists in the reference, but under another
    # schema — the single most likely cause of a surprisingly low score.
    schema_mismatches: list[dict] = field(default_factory=list)
    unmatched_tables: list[str] = field(default_factory=list)

    @property
    def table_match_ratio(self) -> float:
        """How much of *this datasource* the reference can document. Measured
        against the datasource, not the reference: a full ERP reference contains
        tables a given client never uses, and holding that against them would
        warn on every correct assignment."""
        if not self.datasource_tables:
            return 0.0
        return self.matched_tables / self.datasource_tables

    @property
    def is_low_match(self) -> bool:
        return self.table_match_ratio < LOW_MATCH_THRESHOLD

    def as_dict(self) -> dict:
        return {
            "datasource_tables": self.datasource_tables,
            "reference_tables": self.reference_tables,
            "matched_tables": self.matched_tables,
            "matched_columns": self.matched_columns,
            "datasource_columns": self.datasource_columns,
            "table_match_percent": round(self.table_match_ratio * 100),
            "is_low_match": self.is_low_match,
            "schema_mismatches": self.schema_mismatches[:20],
            "schema_mismatch_count": len(self.schema_mismatches),
            "unmatched_tables": self.unmatched_tables[:20],
            "unmatched_table_count": len(self.unmatched_tables),
            "warning": self.warning(),
        }

    def warning(self) -> str:
        if not self.is_low_match:
            return ""
        if self.schema_mismatches:
            schemas = sorted({row["reference_schema"] for row in self.schema_mismatches})
            return (
                f"Only {round(self.table_match_ratio * 100)}% of this datasource's tables matched, "
                f"but {len(self.schema_mismatches)} of them exist in the reference under a different "
                f"schema ({', '.join(schemas)}). The origin system is probably right and the schema "
                f"names differ between the two installs."
            )
        return (
            f"Only {round(self.table_match_ratio * 100)}% of this datasource's tables matched this "
            f"origin system. Check that the right one was selected — the table names look unrelated "
            f"to the reference."
        )


def match_report(datasource, origin_system) -> MatchReport:
    """Compare without writing anything — what the UI shows before importing."""
    reference_tables = {
        (table.schema_name, table.table_name): table
        for table in origin_system.tables.prefetch_related("columns")
    }
    # Same table name under any schema, for the diagnosis below.
    reference_by_name: dict[str, list[str]] = {}
    for schema_name, table_name in reference_tables:
        reference_by_name.setdefault(table_name, []).append(schema_name)

    report = MatchReport(reference_tables=len(reference_tables))

    for table in DsTable.objects.filter(datasource=datasource).prefetch_related("columns"):
        report.datasource_tables += 1
        columns = list(table.columns.all())
        report.datasource_columns += len(columns)

        reference_table = reference_tables.get((table.schema_name, table.table_name))
        if reference_table is None:
            label = f"{table.schema_name}.{table.table_name}"
            other_schemas = [s for s in reference_by_name.get(table.table_name, []) if s != table.schema_name]
            if other_schemas:
                report.schema_mismatches.append(
                    {
                        "table": label,
                        "reference_schema": other_schemas[0],
                    }
                )
            else:
                report.unmatched_tables.append(label)
            continue

        report.matched_tables += 1
        reference_columns = {column.name for column in reference_table.columns.all()}
        report.matched_columns += sum(1 for column in columns if column.name in reference_columns)

    return report


def import_documentation(datasource, origin_system) -> dict:
    """Copy the reference's documentation onto `datasource`'s catalogue.

    Only `ai_description` is written on tables and columns. The structured
    fields (grain, business entity, role, freshness, append-only) are filled
    **only where the target is still empty/unknown** — they have no "suggested"
    counterpart to park a value in, so overwriting would destroy a deliberate
    per-client answer.
    """
    reference_tables = {
        (table.schema_name, table.table_name): table
        for table in origin_system.tables.prefetch_related("columns")
    }

    tables_written = 0
    columns_written = 0
    tables_to_update = []
    columns_to_update = []

    for table in DsTable.objects.filter(datasource=datasource).prefetch_related("columns"):
        reference_table = reference_tables.get((table.schema_name, table.table_name))
        if reference_table is None:
            continue

        documentation = reference_table.documentation
        changed = False
        if documentation:
            table.ai_description = documentation
            changed = True
        # "Fill the blanks only" for the structured fields.
        if not table.grain and reference_table.grain:
            table.grain = reference_table.grain
            changed = True
        if not table.business_entity and reference_table.business_entity:
            table.business_entity = reference_table.business_entity
            changed = True
        if table.table_role in ("", DsTable.TableRole.UNKNOWN) and reference_table.table_role:
            table.table_role = reference_table.table_role
            changed = True
        if table.freshness in ("", DsTable.Freshness.UNKNOWN) and reference_table.freshness:
            table.freshness = reference_table.freshness
            changed = True
        if reference_table.is_append_only and not table.is_append_only:
            table.is_append_only = True
            changed = True
        if changed:
            tables_to_update.append(table)
            tables_written += 1

        reference_columns = {column.name: column for column in reference_table.columns.all()}
        for column in table.columns.all():
            reference_column = reference_columns.get(column.name)
            if reference_column is None:
                continue
            column_documentation = reference_column.documentation
            if not column_documentation:
                continue
            column.ai_description = column_documentation
            columns_to_update.append(column)
            columns_written += 1

    if tables_to_update:
        DsTable.objects.bulk_update(
            tables_to_update,
            ["ai_description", "grain", "business_entity", "table_role", "freshness", "is_append_only"],
        )
    if columns_to_update:
        DsColumn.objects.bulk_update(columns_to_update, ["ai_description"])

    datasource.origin_system = origin_system
    datasource.origin_system_version = origin_system.version
    datasource.save(update_fields=["origin_system", "origin_system_version"])

    report = match_report(datasource, origin_system)
    result = report.as_dict()
    result.update({"tables_written": tables_written, "columns_written": columns_written})
    return result
