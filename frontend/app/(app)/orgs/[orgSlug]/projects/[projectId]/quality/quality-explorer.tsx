"use client";

import Link from "next/link";
import { useState } from "react";
import { useDatasources } from "@/hooks/useCatalog";
import { useProjectQuality } from "@/hooks/useQuality";
import { cn } from "@/lib/utils/cn";
import type { MostlyNullColumn, QualityColumnRef, QualityReport, QualityTableRef } from "@/types/quality";
import { QualityChecksPanel } from "./quality-checks";

type Category = "not_profiled" | "empty_tables" | "without_primary_key" | "mostly_null" | "constant_columns";

type CategoryMeta = {
  key: Category;
  label: string;
  description: string;
  /** Column-level findings show the column (and, for mostly-null, its null %). */
  level: "table" | "column";
};

const CATEGORIES: CategoryMeta[] = [
  {
    key: "not_profiled",
    label: "Not profiled",
    description: "No profiling has run on these tables yet, so nothing below can be said about them.",
    level: "table",
  },
  {
    key: "empty_tables",
    label: "Empty tables",
    description: "Profiled tables holding zero rows.",
    level: "table",
  },
  {
    key: "without_primary_key",
    label: "No primary key",
    description: "Tables with columns but no declared primary key — joins on them rely on guesswork.",
    level: "table",
  },
  {
    key: "mostly_null",
    label: "Mostly null columns",
    description: "Columns where at least half of the profiled rows are null, worst first.",
    level: "column",
  },
  {
    key: "constant_columns",
    label: "Constant columns",
    description: "Columns holding a single distinct value across a non-empty table.",
    level: "column",
  },
];

export function QualityExplorer({
  orgSlug,
  projectId,
  canEdit = false,
  canRun = false,
}: {
  orgSlug: string;
  projectId: number;
  /** `catalog: edit` — create, edit, enable/disable and delete rules. */
  canEdit?: boolean;
  /** `catalog: run` — run a rule, or every check of a data source. */
  canRun?: boolean;
}) {
  const [selected, setSelected] = useState<number[]>([]);
  const { data: datasources } = useDatasources(projectId);
  const { data: report, isLoading, error } = useProjectQuality(projectId, selected);
  const catalogBase = `/orgs/${orgSlug}/projects/${projectId}/catalog`;

  const toggleDatasource = (id: number) =>
    setSelected((current) => (current.includes(id) ? current.filter((d) => d !== id) : [...current, id]));

  return (
    <div className="flex-1 space-y-5 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Quality &amp; Integrity</h1>
        <p className="text-sm text-muted-foreground">
          Findings computed from stored profiling — no query is run against your sources to produce them. Rules and
          referential-integrity checks, further down, do query the source (read-only, bounded).
        </p>
      </div>

      {datasources && datasources.length > 0 && (
        <div role="group" aria-label="Filter by data source" className="flex flex-wrap items-center gap-1.5">
          <FilterChip label="All data sources" active={selected.length === 0} onClick={() => setSelected([])} />
          {datasources.map((datasource) => (
            <FilterChip
              key={datasource.id}
              label={datasource.name}
              active={selected.includes(datasource.id)}
              onClick={() => toggleDatasource(datasource.id)}
            />
          ))}
        </div>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !report ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load quality findings."}</p>
      ) : (
        <>
          <QualityReportView report={report} catalogBase={catalogBase} />
          {report.table_count > 0 && (
            <QualityChecksPanel
              projectId={projectId}
              catalogBase={catalogBase}
              datasources={datasources ?? []}
              selectedDatasourceIds={selected}
              canEdit={canEdit}
              canRun={canRun}
            />
          )}
        </>
      )}
    </div>
  );
}

function QualityReportView({ report, catalogBase }: { report: QualityReport; catalogBase: string }) {
  if (report.table_count === 0) {
    return (
      <EmptyState catalogBase={catalogBase}>
        No table is catalogued yet. Introspect a data source in Schema Explorer, then run profiling there — the
        findings on this screen are built from that profiling.
      </EmptyState>
    );
  }

  const coverage = Math.round((report.profiled_count / report.table_count) * 100);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
        <Tile label="Tables" value={report.table_count} />
        <Tile label="Profiled" value={`${report.profiled_count}/${report.table_count}`} hint={`${coverage}% coverage`} />
        {CATEGORIES.map((category) => (
          <Tile
            key={category.key}
            label={category.label}
            value={report[category.key].length}
            warn={category.key !== "not_profiled" && report[category.key].length > 0}
          />
        ))}
      </div>

      {report.profiled_count === 0 ? (
        <EmptyState catalogBase={catalogBase}>
          None of these tables has been profiled yet, so there is nothing to assess. Profiling must run first: open a
          data source in Schema Explorer and run profiling for its tables, then come back here.
        </EmptyState>
      ) : (
        CATEGORIES.map((category) => (
          <FindingSection key={category.key} meta={category} rows={report[category.key]} catalogBase={catalogBase} />
        ))
      )}
    </div>
  );
}

function FindingSection({
  meta,
  rows,
  catalogBase,
}: {
  meta: CategoryMeta;
  rows: (QualityTableRef | QualityColumnRef | MostlyNullColumn)[];
  catalogBase: string;
}) {
  const headingId = `quality-${meta.key}`;
  return (
    <section aria-labelledby={headingId} className="space-y-2">
      <div>
        <h2 id={headingId} className="text-sm font-semibold text-foreground">
          {meta.label} <span className="font-normal text-muted-foreground">({rows.length})</span>
        </h2>
        <p className="text-xs text-muted-foreground">{meta.description}</p>
      </div>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">None found.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Data source</th>
                <th className="px-3 py-2 font-medium">Table</th>
                {meta.level === "column" && <th className="px-3 py-2 font-medium">Column</th>}
                {meta.key === "mostly_null" && <th className="px-3 py-2 font-medium">Null %</th>}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={"column_id" in row ? `c${row.column_id}` : `t${row.table_id}`} className="border-t border-border">
                  <td className="px-3 py-2 text-muted-foreground">{row.datasource}</td>
                  <td className="px-3 py-2">
                    <Link
                      href={`${catalogBase}?openTable=${row.table_id}`}
                      className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                    >
                      {row.table}
                    </Link>
                  </td>
                  {"column" in row && <td className="px-3 py-2 font-mono text-xs text-foreground">{row.column}</td>}
                  {"null_percent" in row && <td className="px-3 py-2 text-foreground">{row.null_percent}%</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function EmptyState({ catalogBase, children }: { catalogBase: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2 rounded-lg border border-dashed border-border p-6 text-center">
      <p className="text-sm text-muted-foreground">{children}</p>
      <Link href={catalogBase} className="text-sm font-medium text-primary hover:underline">
        Open Schema Explorer
      </Link>
    </div>
  );
}

function FilterChip({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
        active ? "border-primary bg-primary/10 text-primary" : "border-border text-muted-foreground hover:text-foreground"
      )}
    >
      {label}
    </button>
  );
}

function Tile({ label, value, hint, warn }: { label: string; value: number | string; hint?: string; warn?: boolean }) {
  return (
    <div className="rounded-lg border border-border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("text-lg font-semibold", warn ? "text-warning" : "text-foreground")}>{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}
