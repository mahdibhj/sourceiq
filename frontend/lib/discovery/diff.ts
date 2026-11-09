import type { DsTableSummary, SchemaPreview, TableRef } from "@/types/catalog";

/**
 * What a source exposes against what the catalog holds — the Discovery
 * screen's three lists. Pure, so the screen and its tests agree on the rule.
 *
 * Objects are matched on `(schema_name, table_name)`, exactly like the
 * introspection picker and the introspect endpoint. A table split out of an
 * API record (`api_source.parent` set) is never listed by the source — it is
 * derived from its parent endpoint — so it is reported apart and never as
 * "missing".
 */

export type DiscoveryDiff = {
  /** In the source, not catalogued yet. */
  newObjects: TableRef[];
  /** Catalogued, and still exposed by the source. */
  catalogued: DsTableSummary[];
  /** Catalogued, but the source no longer exposes it. */
  missing: DsTableSummary[];
  /** Child tables of API endpoints — derived, never in the source listing. */
  derived: DsTableSummary[];
};

export function objectKey(schemaName: string, tableName: string): string {
  return `${schemaName}::${tableName}`;
}

function compareRef(a: TableRef, b: TableRef): number {
  return (
    a.schema_name.localeCompare(b.schema_name, undefined, { numeric: true, sensitivity: "base" }) ||
    a.table_name.localeCompare(b.table_name, undefined, { numeric: true, sensitivity: "base" })
  );
}

export function diffSourceAndCatalog(preview: SchemaPreview, tables: DsTableSummary[]): DiscoveryDiff {
  const inSource = new Set<string>();
  for (const schema of preview) {
    for (const table of schema.tables) inSource.add(objectKey(schema.schema_name, table));
  }
  const inCatalog = new Set(tables.map((table) => objectKey(table.schema_name, table.table_name)));

  const newObjects: TableRef[] = [];
  const seen = new Set<string>();
  for (const schema of preview) {
    for (const table of schema.tables) {
      const key = objectKey(schema.schema_name, table);
      if (inCatalog.has(key) || seen.has(key)) continue;
      seen.add(key);
      newObjects.push({ schema_name: schema.schema_name, table_name: table });
    }
  }

  const catalogued: DsTableSummary[] = [];
  const missing: DsTableSummary[] = [];
  const derived: DsTableSummary[] = [];
  for (const table of tables) {
    if (table.api_source?.parent) derived.push(table);
    else if (inSource.has(objectKey(table.schema_name, table.table_name))) catalogued.push(table);
    else missing.push(table);
  }

  return {
    newObjects: newObjects.sort(compareRef),
    catalogued: catalogued.sort(compareRef),
    missing: missing.sort(compareRef),
    derived: derived.sort(compareRef),
  };
}

/**
 * The `tables` body for `POST datasources/{id}/introspect/`. That endpoint
 * treats the list as the complete desired set and deletes every catalogued
 * table left out, so the request keeps everything still in the source and adds
 * the selection. Tables the source no longer exposes cannot be re-read (the
 * introspection would fail on them), so they are left out — and therefore
 * removed; the screen asks for confirmation before that happens.
 */
export function introspectionRequest(diff: DiscoveryDiff, selected: TableRef[]): TableRef[] {
  const request: TableRef[] = [];
  const seen = new Set<string>();
  const add = (ref: TableRef) => {
    const key = objectKey(ref.schema_name, ref.table_name);
    if (seen.has(key)) return;
    seen.add(key);
    request.push({ schema_name: ref.schema_name, table_name: ref.table_name });
  };
  diff.catalogued.forEach(add);
  selected.forEach(add);
  return request;
}
