// Catalog Data's "Filter" comparison/matching logic — kept out of
// workflow-execution-view.tsx (a "use client" module) in its own
// framework-agnostic file so it can also be called from
// `app/catalog-data/page.tsx`, a Server Component: "See all data" now shows
// the *filtered* content when the node it was opened from has Filter enabled,
// not the whole unfiltered export (previously it always dumped everything,
// ignoring Filter entirely). `workflow-execution-view.tsx` re-exports these
// two so existing imports (including its own test file) keep working
// unchanged.
import { CATALOG_DATA_GROUPS, CATALOG_FILTER_FIELDS_BY_GROUP, type CatalogDataGroup, type CatalogFilterOperator } from "@/types/agentsStudio";

// Which Catalog Data Group a Filter field key belongs to (the inverse of
// CATALOG_FILTER_FIELDS_BY_GROUP) — determines which one of a fetched catalog
// export's groups (tables/columns/relations) the Filter actually narrows
// down; other enabled groups on the same node are unaffected (they're not
// what was configured to be filtered).
export function catalogFilterFieldGroup(fieldKey: string): CatalogDataGroup | null {
  for (const group of CATALOG_DATA_GROUPS) {
    if (CATALOG_FILTER_FIELDS_BY_GROUP[group].some((f) => f.key === fieldKey)) return group;
  }
  return null;
}

// Which id(s) on a real catalog record a given Filter field key actually
// compares — most fields are simply the record's own id (table_id, column_id,
// relation_id), but a few read a *different* property: Columns' "Parent
// Table ID" reads the column's own parent table id (DsColumn.ds_table);
// Relations' "From Table ID"/"To Table ID" read one side each
// (TableRelationSerializer's from_table_id/to_table_id); "From/To Table ID"
// reads *both* — a record matches "in" if either side is in the comparison
// set, so "not in" naturally means neither side is.
function catalogFilterCompareValues(fieldKey: string, record: Record<string, unknown>): unknown[] {
  if (fieldKey === "column_parent_table_id") return [record.ds_table];
  if (fieldKey === "relation_from_table_id") return [record.from_table_id];
  if (fieldKey === "relation_to_table_id") return [record.to_table_id];
  if (fieldKey === "relation_from_or_to_table_id") return [record.from_table_id, record.to_table_id];
  return [record.id];
}

// The real catalog records whose id(s) at `fieldKey`
// (catalogFilterCompareValues) are in/not in the Filter's comparison array —
// string-compared so a numeric id and its JSON/string equivalent both match
// regardless of which type the source data happens to use.
export function filterCatalogRecordsById<T extends { id: number }>(
  records: T[],
  comparisonArray: unknown[],
  operator: CatalogFilterOperator,
  fieldKey: string
): T[] {
  const idSet = new Set(comparisonArray.map((v) => String(v)));
  return records.filter((record) => {
    const isIn = catalogFilterCompareValues(fieldKey, record as unknown as Record<string, unknown>).some((v) => idSet.has(String(v)));
    return operator === "in" ? isIn : !isIn;
  });
}
