"use client";

import Link from "next/link";
import { useState } from "react";
import { ColumnLineageList } from "@/components/column-lineage-list";
import { StatusPill } from "@/components/ui/status-pill";
import { useProjectLineage } from "@/hooks/useLineage";
import type { KpiStatus } from "@/types/kpis";
import type { LineageAggregation, LineageKpi, LineageKpiRole, LineageQuery } from "@/types/lineage";
import { RoutinesSection } from "./routines-section";

const KPI_STATUS_TONE: Record<KpiStatus, "neutral" | "warning" | "success"> = {
  draft: "warning",
  validated: "success",
  rejected: "neutral",
};

const ROLE_LABELS: Record<LineageKpiRole, string> = {
  numerator: "Numerator",
  denominator: "Denominator",
  filter: "Filter",
  grouping: "Grouping",
};

const AGGREGATION_LABELS: Record<LineageAggregation, string> = {
  sum: "Sum",
  avg: "Average",
  count: "Count",
  count_distinct: "Count distinct",
  min: "Min",
  max: "Max",
  none: "—",
};

/**
 * Data Lineage: where each KPI's numbers come from, which source tables each
 * final SQL query reads, and which tables the sources' own views and
 * procedures read and write. Plain lists rather than a graph — the backend
 * parses the SQL and definitions and reads stored KPI lineage, nothing is
 * executed. `canScan` (sqldev `run`) shows the routine scan buttons.
 */
export function LineageExplorer({
  orgSlug,
  projectId,
  canScan = false,
}: {
  orgSlug: string;
  projectId: number;
  canScan?: boolean;
}) {
  const { data: lineage, isLoading, error } = useProjectLineage(projectId);
  const base = `/orgs/${orgSlug}/projects/${projectId}`;

  return (
    <div className="flex-1 space-y-6 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Data Lineage</h1>
        <p className="text-sm text-muted-foreground">
          Which source columns each KPI is computed from, which source tables each final SQL query reads, and which tables
          the sources&apos; views and procedures read and write. SQL and definitions are parsed, never executed.
        </p>
      </div>

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !lineage ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load data lineage."}</p>
      ) : (
        <>
          <section aria-labelledby="lineage-kpis" className="space-y-3">
            <div>
              <h2 id="lineage-kpis" className="text-sm font-semibold text-foreground">
                KPI → source columns <span className="font-normal text-muted-foreground">({lineage.kpis.length})</span>
              </h2>
              <p className="text-xs text-muted-foreground">
                KPIs with at least one linked source column. Rejected and archived KPIs are left out.
              </p>
            </div>
            {lineage.kpis.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No KPI is linked to a source column yet. Link columns from a KPI&apos;s detail in{" "}
                <Link href={`${base}/kpis`} className="text-primary hover:underline">
                  Business Rules &amp; KPIs
                </Link>
                .
              </p>
            ) : (
              lineage.kpis.map((kpi) => <KpiLineageCard key={kpi.id} kpi={kpi} base={base} />)
            )}
          </section>

          <section aria-labelledby="lineage-queries" className="space-y-3">
            <div>
              <h2 id="lineage-queries" className="text-sm font-semibold text-foreground">
                SQL queries → source tables{" "}
                <span className="font-normal text-muted-foreground">({lineage.queries.length})</span>
              </h2>
              <p className="text-xs text-muted-foreground">
                Queries marked final in SQL Intelligence. Drafts and archived queries are left out.
              </p>
            </div>
            {lineage.queries.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No final SQL query yet. Mark a worksheet as final in{" "}
                <Link href={`${base}/sqldev`} className="text-primary hover:underline">
                  SQL Intelligence
                </Link>{" "}
                to see what it reads.
              </p>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-border">
                <table className="w-full text-sm">
                  <thead className="bg-muted text-left text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 font-medium">Query</th>
                      <th className="px-3 py-2 font-medium">Data source</th>
                      <th className="px-3 py-2 font-medium">Source tables read</th>
                    </tr>
                  </thead>
                  <tbody>
                    {lineage.queries.map((query) => (
                      <QueryLineageRow key={query.id} query={query} base={base} />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <RoutinesSection
            projectId={projectId}
            base={base}
            routines={lineage.routines ?? []}
            scans={lineage.routine_scans ?? []}
            canScan={canScan}
          />
        </>
      )}
    </div>
  );
}

function KpiLineageCard({ kpi, base }: { kpi: LineageKpi; base: string }) {
  return (
    <div className="rounded-lg border border-border">
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Link
          href={`${base}/kpis?openKpi=${kpi.id}`}
          className="text-sm font-medium text-foreground hover:text-primary hover:underline"
        >
          {kpi.name}
        </Link>
        <StatusPill tone={KPI_STATUS_TONE[kpi.status] ?? "neutral"}>{kpi.status}</StatusPill>
      </div>
      <table className="w-full text-sm">
        <thead className="text-left text-xs text-muted-foreground">
          <tr>
            <th className="px-3 py-1.5 font-medium">Data source</th>
            <th className="px-3 py-1.5 font-medium">Table</th>
            <th className="px-3 py-1.5 font-medium">Column</th>
            <th className="px-3 py-1.5 font-medium">Role</th>
            <th className="px-3 py-1.5 font-medium">Aggregation</th>
          </tr>
        </thead>
        <tbody>
          {kpi.columns.map((column) => (
            <tr key={`${column.column_id}-${column.role}`} className="border-t border-border">
              <td className="px-3 py-1.5 text-muted-foreground">{column.datasource}</td>
              <td className="px-3 py-1.5">
                <Link
                  href={`${base}/catalog?openTable=${column.table_id}`}
                  className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                >
                  {column.table}
                </Link>
              </td>
              <td className="px-3 py-1.5 font-mono text-xs text-foreground">{column.column}</td>
              <td className="px-3 py-1.5 text-muted-foreground">{ROLE_LABELS[column.role] ?? column.role}</td>
              <td className="px-3 py-1.5 text-muted-foreground">
                {AGGREGATION_LABELS[column.aggregation] ?? column.aggregation}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function QueryLineageRow({ query, base }: { query: LineageQuery; base: string }) {
  const hasNotes = query.unresolved.length > 0 || query.ambiguous.length > 0;
  const [showColumns, setShowColumns] = useState(false);
  const columns = query.columns ?? [];
  const meta = query.column_lineage;
  return (
    <tr className="border-t border-border align-top">
      <td className="px-3 py-2">
        <Link
          href={`${base}/sqldev?openQueryExec=${query.id}`}
          className="font-medium text-foreground hover:text-primary hover:underline"
        >
          {query.name}
        </Link>
      </td>
      <td className="px-3 py-2 text-muted-foreground">{query.datasource}</td>
      <td className="space-y-1 px-3 py-2">
        {query.tables.length === 0 ? (
          <p className="text-xs text-muted-foreground">Reads no catalogued table.</p>
        ) : (
          <ul className="flex flex-wrap gap-x-3 gap-y-0.5">
            {query.tables.map((table) => (
              <li key={table.id}>
                <Link
                  href={`${base}/catalog?openTable=${table.id}`}
                  title={table.reference}
                  className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                >
                  {table.table}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {hasNotes && (
          <div className="space-y-0.5 text-[11px] text-muted-foreground">
            {query.unresolved.length > 0 && (
              <p>
                Not in the catalog: <span className="font-mono">{query.unresolved.join(", ")}</span>
              </p>
            )}
            {query.ambiguous.length > 0 && (
              <p>
                Matches several catalogued tables: <span className="font-mono">{query.ambiguous.join(", ")}</span>
              </p>
            )}
          </div>
        )}
        {meta && (
          <div className="pt-1">
            <button
              type="button"
              aria-expanded={showColumns}
              onClick={() => setShowColumns((open) => !open)}
              className="text-[11px] font-medium text-primary hover:underline"
            >
              {showColumns ? "Hide" : "Show"} column lineage
              {meta.status === "failed" ? " (unavailable)" : ` (${columns.length})`}
            </button>
            {showColumns && (
              <div className="mt-1 rounded-md border border-border p-2">
                <ColumnLineageList columns={columns} meta={meta} catalogBase={`${base}/catalog`} />
              </div>
            )}
          </div>
        )}
      </td>
    </tr>
  );
}
