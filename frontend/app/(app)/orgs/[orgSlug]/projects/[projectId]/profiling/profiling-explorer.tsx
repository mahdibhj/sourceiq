"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useDatasources, useTable } from "@/hooks/useCatalog";
import { useProfileDatasource, useProfileTable, useProjectProfiling } from "@/hooks/useProfiling";
import { cn } from "@/lib/utils/cn";
import type { ProfilingDatasource, ProfilingTable } from "@/types/profiling";

/** How long the screen keeps re-reading coverage after queuing profiling —
 * the work runs in the background, one table at a time. */
const POLL_MS = 3000;
const POLL_WINDOW_MS = 60_000;

/**
 * Data Profiling: project-wide coverage — which tables are profiled, their
 * size, how many of their columns are mostly null — with the actions that run
 * profiling (`catalog: run`) and a column-level drill-down. The overview reads
 * stored profiling only; only the explicit actions reach the source.
 */
export function ProfilingExplorer({
  orgSlug,
  projectId,
  canRun,
}: {
  orgSlug: string;
  projectId: number;
  canRun: boolean;
}) {
  const [datasourceIds, setDatasourceIds] = useState<number[]>([]);
  const [polling, setPolling] = useState(false);
  const [expandedTableId, setExpandedTableId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const { data: datasources } = useDatasources(projectId);
  const { data: profiling, isLoading, error } = useProjectProfiling(projectId, datasourceIds, {
    refetchInterval: polling ? POLL_MS : false,
  });
  const profileTable = useProfileTable(projectId);
  const profileDatasource = useProfileDatasource(projectId);
  const catalogBase = `/orgs/${orgSlug}/projects/${projectId}/catalog`;

  useEffect(() => {
    if (!polling) return;
    const timer = setTimeout(() => setPolling(false), POLL_WINDOW_MS);
    return () => clearTimeout(timer);
  }, [polling]);

  const toggleDatasource = (id: number) =>
    setDatasourceIds((current) => (current.includes(id) ? current.filter((d) => d !== id) : [...current, id]));

  const runTable = async (table: ProfilingTable) => {
    setActionError(null);
    try {
      await profileTable.mutateAsync(table.id);
      setNotice(`Profiling queued for ${table.schema_name}.${table.table_name}.`);
      setPolling(true);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger profiling.");
    }
  };

  const runDatasource = async (datasource: ProfilingDatasource, scope: "all" | "unprofiled") => {
    setActionError(null);
    try {
      const result = await profileDatasource.mutateAsync({ datasourceId: datasource.id, scope });
      setNotice(`Profiling queued for ${result.count} table${result.count === 1 ? "" : "s"} of ${datasource.name}.`);
      setPolling(true);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger bulk profiling.");
    }
  };

  const coverage =
    profiling && profiling.table_count > 0 ? Math.round((profiling.profiled_count / profiling.table_count) * 100) : 0;
  const nullHeavy = profiling?.datasources.reduce((sum, ds) => sum + ds.null_heavy_column_count, 0) ?? 0;

  return (
    <div className="flex-1 space-y-5 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Data Profiling</h1>
        <p className="text-sm text-muted-foreground">
          Profiling coverage across every catalogued table. This overview reads stored statistics; profiling itself runs
          read-only, bounded queries against the source, only when you ask for it.
        </p>
      </div>

      {datasources && datasources.length > 1 && (
        <div role="group" aria-label="Filter by data source" className="flex flex-wrap items-center gap-1.5">
          <FilterChip label="All data sources" active={datasourceIds.length === 0} onClick={() => setDatasourceIds([])} />
          {datasources.map((datasource) => (
            <FilterChip
              key={datasource.id}
              label={datasource.name}
              active={datasourceIds.includes(datasource.id)}
              onClick={() => toggleDatasource(datasource.id)}
            />
          ))}
        </div>
      )}

      {notice && (
        <p role="status" className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-primary">
          {notice} Results appear here as each table finishes.
        </p>
      )}
      {actionError && (
        <p role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
          {actionError}
        </p>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error || !profiling ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load profiling."}</p>
      ) : profiling.table_count === 0 ? (
        <p className="text-sm text-muted-foreground">
          No table is catalogued yet. Pick the tables to catalogue in{" "}
          <Link href={`/orgs/${orgSlug}/projects/${projectId}/discovery`} className="text-primary hover:underline">
            Discovery
          </Link>{" "}
          or{" "}
          <Link href={catalogBase} className="text-primary hover:underline">
            Schema Explorer
          </Link>
          , then profile them here.
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Tile label="Tables" value={profiling.table_count} />
            <Tile label="Profiled" value={`${profiling.profiled_count}/${profiling.table_count}`} hint={`${coverage}% coverage`} />
            <Tile label="Not profiled" value={profiling.table_count - profiling.profiled_count} />
            <Tile
              label="Null-heavy columns"
              value={nullHeavy}
              hint={`≥ ${profiling.null_heavy_threshold_percent}% null`}
              warn={nullHeavy > 0}
            />
          </div>

          {profiling.datasources.map((datasource) => (
            <section key={datasource.id} aria-labelledby={`profiling-ds-${datasource.id}`} className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 id={`profiling-ds-${datasource.id}`} className="text-sm font-semibold text-foreground">
                    {datasource.name}
                  </h2>
                  <p className="text-xs text-muted-foreground">
                    {datasource.profiled_count}/{datasource.table_count} tables profiled
                    {datasource.null_heavy_column_count > 0 &&
                      ` · ${datasource.null_heavy_column_count} null-heavy column${datasource.null_heavy_column_count === 1 ? "" : "s"}`}
                  </p>
                </div>
                {canRun && datasource.table_count > 0 && (
                  <div className="flex gap-2">
                    {datasource.profiled_count < datasource.table_count && (
                      <Button
                        variant="secondary"
                        onClick={() => runDatasource(datasource, "unprofiled")}
                        disabled={profileDatasource.isPending}
                        aria-label={`Profile unprofiled tables of ${datasource.name}`}
                      >
                        Profile unprofiled
                      </Button>
                    )}
                    <Button
                      onClick={() => runDatasource(datasource, "all")}
                      disabled={profileDatasource.isPending}
                      aria-label={`Profile all tables of ${datasource.name}`}
                    >
                      Profile all
                    </Button>
                  </div>
                )}
              </div>

              {datasource.tables.length === 0 ? (
                <p className="text-xs text-muted-foreground">No table of this data source is catalogued yet.</p>
              ) : (
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full text-sm">
                    <thead className="bg-muted text-left text-xs text-muted-foreground">
                      <tr>
                        <th className="px-3 py-2 font-medium">Table</th>
                        <th className="px-3 py-2 text-right font-medium">Rows</th>
                        <th className="px-3 py-2 font-medium">Profiled</th>
                        <th className="px-3 py-2 text-right font-medium">Columns</th>
                        <th className="px-3 py-2 text-right font-medium">Null-heavy</th>
                        <th className="px-3 py-2 text-right font-medium">
                          <span className="sr-only">Actions</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {datasource.tables.map((table) => {
                        const name = `${table.schema_name}.${table.table_name}`;
                        const expanded = expandedTableId === table.id;
                        return (
                          <Fragment key={table.id}>
                            <tr className="border-t border-border">
                              <td className="px-3 py-1.5">
                                <button
                                  type="button"
                                  onClick={() => setExpandedTableId(expanded ? null : table.id)}
                                  aria-expanded={expanded}
                                  aria-label={`${expanded ? "Hide" : "Show"} column statistics of ${name}`}
                                  className="flex items-center gap-1.5 text-left text-foreground hover:text-primary"
                                >
                                  <span aria-hidden="true" className="text-muted-foreground">
                                    {expanded ? "▾" : "▸"}
                                  </span>
                                  {name}
                                </button>
                              </td>
                              <td className="px-3 py-1.5 text-right tabular-nums">
                                {table.row_count === null ? "—" : table.row_count.toLocaleString()}
                              </td>
                              <td className="px-3 py-1.5">
                                {table.profiled ? (
                                  <span className="text-success">Yes</span>
                                ) : (
                                  <span className="text-muted-foreground">Not profiled</span>
                                )}
                              </td>
                              <td className="px-3 py-1.5 text-right tabular-nums">
                                {table.profiled
                                  ? `${table.profiled_column_count}/${table.column_count}`
                                  : table.column_count}
                              </td>
                              <td
                                className={cn(
                                  "px-3 py-1.5 text-right tabular-nums",
                                  table.null_heavy_column_count > 0 && "text-warning"
                                )}
                              >
                                {table.profiled ? table.null_heavy_column_count : "—"}
                              </td>
                              <td className="px-3 py-1.5 text-right">
                                <div className="flex items-center justify-end gap-3 text-xs">
                                  <Link href={`${catalogBase}?openTable=${table.id}`} className="text-primary hover:underline">
                                    Open
                                  </Link>
                                  {canRun && (
                                    <button
                                      type="button"
                                      onClick={() => runTable(table)}
                                      disabled={profileTable.isPending}
                                      aria-label={`Profile ${name}`}
                                      className="font-medium text-primary hover:underline disabled:opacity-50"
                                    >
                                      {table.profiled ? "Re-profile" : "Profile"}
                                    </button>
                                  )}
                                </div>
                              </td>
                            </tr>
                            {expanded && (
                              <tr className="border-t border-border bg-muted/40">
                                <td colSpan={6} className="px-3 py-2">
                                  <ColumnStats
                                    tableId={table.id}
                                    profiled={table.profiled}
                                    threshold={profiling.null_heavy_threshold_percent}
                                  />
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          ))}
        </>
      )}
    </div>
  );
}

function formatValue(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

function formatPercent(value: number | null): string {
  return value === null ? "—" : `${value}%`;
}

/** Column-level statistics, as `GET /tables/{id}/` returns them — that
 * endpoint already applies the data-exposure policy, so min/max simply are
 * absent when the source may not expose values. */
function ColumnStats({ tableId, profiled, threshold }: { tableId: number; profiled: boolean; threshold: number }) {
  const { data: table, isLoading, error } = useTable(tableId);
  if (isLoading) return <p className="text-xs text-muted-foreground">Loading columns…</p>;
  if (error || !table)
    return <p className="text-xs text-error">{error instanceof Error ? error.message : "Failed to load columns."}</p>;
  if (table.columns.length === 0) return <p className="text-xs text-muted-foreground">No column catalogued.</p>;
  return (
    <div className="space-y-1">
      {!profiled && (
        <p className="text-xs text-muted-foreground">Not profiled yet — only names and types are known.</p>
      )}
      <table className="w-full text-xs" aria-label={`Columns of ${table.schema_name}.${table.table_name}`}>
        <thead className="text-left text-muted-foreground">
          <tr>
            <th className="py-1 pr-3 font-medium">Column</th>
            <th className="py-1 pr-3 font-medium">Type</th>
            <th className="py-1 pr-3 text-right font-medium">Null %</th>
            <th className="py-1 pr-3 text-right font-medium">Distinct %</th>
            <th className="py-1 pr-3 font-medium">Min</th>
            <th className="py-1 font-medium">Max</th>
          </tr>
        </thead>
        <tbody>
          {table.columns.map((column) => (
            <tr key={column.id} className="border-t border-border/60">
              <td className="py-1 pr-3 text-foreground">
                {column.name}
                {column.is_primary_key && <span className="ml-1 text-[10px] text-muted-foreground">PK</span>}
              </td>
              <td className="py-1 pr-3 text-muted-foreground">{column.data_type}</td>
              <td
                className={cn(
                  "py-1 pr-3 text-right tabular-nums",
                  column.null_percentage !== null && column.null_percentage >= threshold && "text-warning"
                )}
              >
                {formatPercent(column.null_percentage)}
              </td>
              <td className="py-1 pr-3 text-right tabular-nums">{formatPercent(column.distinct_percentage)}</td>
              <td className="max-w-[160px] truncate py-1 pr-3">{formatValue(column.profiling_stats?.min)}</td>
              <td className="max-w-[160px] truncate py-1">{formatValue(column.profiling_stats?.max)}</td>
            </tr>
          ))}
        </tbody>
      </table>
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
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}
