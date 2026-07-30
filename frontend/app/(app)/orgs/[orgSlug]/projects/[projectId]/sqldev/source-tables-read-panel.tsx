"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { ColumnLineageList } from "@/components/column-lineage-list";
import { useQueryExec, useQueryExecLineage } from "@/hooks/useSqldev";

/**
 * The catalogued source tables the worksheet's saved SQL reads — parsed by the
 * backend, never executed. Unlike "Relevant tables" (what the agent is shown),
 * this is what the query actually touches, so it follows `source_sql`: save new
 * SQL and the list is re-parsed.
 *
 * Each table opens in the Catalog through the same `?openTable=` deep link the
 * AI Logs scope links use. References the parser could not pin to exactly one
 * catalogued table are listed as plain notes — there is nothing to link to.
 *
 * Below the tables, the column-level mapping (output column ← source columns)
 * when the backend could trace it (SQL_DEV.md §7); a parse failure is shown
 * as such and leaves the table list untouched.
 */
export function SourceTablesReadPanel({ queryExecId, projectId }: { queryExecId: number; projectId: number }) {
  const { orgSlug } = useParams<{ orgSlug: string }>();
  const { data: queryExec } = useQueryExec(queryExecId);
  const sourceSql = queryExec?.source_sql;
  const { data: lineage, isLoading, error } = useQueryExecLineage(queryExecId, sourceSql);

  if (sourceSql === "") {
    return <p className="p-1 text-xs text-muted-foreground">No SQL yet.</p>;
  }
  if (isLoading || !lineage) {
    if (error) {
      return (
        <p className="p-1 text-xs text-error">
          {error instanceof Error ? error.message : "Failed to load the tables this query reads."}
        </p>
      );
    }
    return <p className="p-1 text-xs text-muted-foreground">Loading…</p>;
  }

  const catalogBase = `/orgs/${orgSlug}/projects/${projectId}/catalog`;
  const hasNotes = lineage.unresolved.length > 0 || lineage.ambiguous.length > 0;

  return (
    <div className="space-y-2">
      {lineage.tables.length === 0 ? (
        <p className="p-1 text-xs text-muted-foreground">This SQL reads no catalogued table.</p>
      ) : (
        <ul className="space-y-0.5">
          {lineage.tables.map((table) => (
            <li key={table.id}>
              <Link
                href={`${catalogBase}?openTable=${table.id}`}
                title={table.reference}
                className="block truncate rounded-md px-1 py-0.5 font-mono text-xs text-foreground hover:bg-muted hover:text-primary"
              >
                {table.schema_name}.{table.table_name}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {hasNotes && (
        <div className="space-y-1 text-[11px] text-muted-foreground">
          {lineage.unresolved.length > 0 && (
            <p>
              Not in the catalog: <span className="font-mono">{lineage.unresolved.join(", ")}</span>
            </p>
          )}
          {lineage.ambiguous.length > 0 && (
            <p>
              Matches several catalogued tables: <span className="font-mono">{lineage.ambiguous.join(", ")}</span>
            </p>
          )}
        </div>
      )}
      {lineage.column_lineage && lineage.column_lineage.status !== "empty" && (
        <div className="space-y-1 border-t border-border pt-2">
          <p className="px-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Columns</p>
          <div className="px-1">
            <ColumnLineageList
              columns={lineage.columns ?? []}
              meta={lineage.column_lineage}
              catalogBase={catalogBase}
            />
          </div>
        </div>
      )}
    </div>
  );
}
