"use client";

import Link from "next/link";
import type { ColumnLineageItem, ColumnLineageMeta, ColumnLineageSource } from "@/types/lineage";

/**
 * Column-level lineage of one query or view: each output column ← the source
 * columns it is computed from (`column_lineage.py`, SQL_DEV.md §7). Resolved
 * sources link to their table in Schema Explorer; unresolved and ambiguous
 * ones are shown as written, never pinned to a guess. A failed parse says so —
 * the table-level lineage shown next to it does not depend on it.
 */
export function ColumnLineageList({
  columns,
  meta,
  catalogBase,
}: {
  columns: ColumnLineageItem[];
  meta: ColumnLineageMeta;
  /** `/orgs/{org}/projects/{id}/catalog` */
  catalogBase: string;
}) {
  if (meta.status === "failed") {
    return <p className="text-[11px] text-muted-foreground">Column lineage unavailable: {meta.error}</p>;
  }
  if (meta.status === "empty" || columns.length === 0) {
    return <p className="text-[11px] text-muted-foreground">No output column.</p>;
  }
  return (
    <div className="space-y-1">
      <ul className="space-y-0.5">
        {columns.map((item, index) => (
          <li key={`${item.output}-${index}`} className="flex flex-wrap items-baseline gap-x-1.5 text-xs">
            <span className="font-mono font-medium text-foreground">{item.output}</span>
            <span aria-hidden className="text-muted-foreground">
              ←
            </span>
            {item.sources.length === 0 ? (
              <span className="text-muted-foreground">computed, no source column</span>
            ) : (
              item.sources.map((source, i) => (
                <span key={`${source.reference}-${i}`}>
                  <SourceLabel source={source} catalogBase={catalogBase} />
                  {i < item.sources.length - 1 && <span className="text-muted-foreground">,</span>}
                </span>
              ))
            )}
            {item.transformation === "derived" && item.sources.length > 0 && (
              <span className="text-[10px] uppercase tracking-wide text-muted-foreground">derived</span>
            )}
          </li>
        ))}
      </ul>
      {meta.warnings.map((warning) => (
        <p key={warning} className="text-[11px] text-warning">
          {warning}
        </p>
      ))}
    </div>
  );
}

function SourceLabel({ source, catalogBase }: { source: ColumnLineageSource; catalogBase: string }) {
  if (source.status === "resolved" && source.table_id !== null) {
    return (
      <Link
        href={`${catalogBase}?openTable=${source.table_id}`}
        className="font-mono text-foreground hover:text-primary hover:underline"
      >
        {source.table}.{source.column}
      </Link>
    );
  }
  const note = source.status === "ambiguous" ? "matches several catalogued columns" : "not in the catalog";
  return (
    <span className="font-mono text-muted-foreground" title={note}>
      {source.reference} <span className="font-sans text-[10px]">({note})</span>
    </span>
  );
}
