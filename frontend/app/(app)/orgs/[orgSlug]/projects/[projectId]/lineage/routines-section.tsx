"use client";

import Link from "next/link";
import { useState } from "react";
import { ColumnLineageList } from "@/components/column-lineage-list";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { StatusPill } from "@/components/ui/status-pill";
import { useScanRoutines, useSourceRoutine } from "@/hooks/useLineage";
import type { RoutineKind, RoutineScanState, RoutineTableRef, SourceRoutine } from "@/types/lineage";

const KIND_LABELS: Record<RoutineKind, string> = {
  view: "View",
  procedure: "Procedure",
  function: "Function",
};

export function routineLabel(routine: Pick<SourceRoutine, "schema_name" | "name" | "signature" | "kind">) {
  const name = routine.schema_name ? `${routine.schema_name}.${routine.name}` : routine.name;
  return routine.kind === "view" ? name : `${name}(${routine.signature})`;
}

function scanSummary(scan: RoutineScanState): string {
  switch (scan.status) {
    case null:
      return "Never scanned.";
    case "queued":
      return "Scan queued…";
    case "running":
      return "Scanning…";
    case "failed":
      return `Last scan failed: ${scan.error || "unknown error"}`;
    case "success": {
      const when = scan.finished_at ? ` on ${new Date(scan.finished_at).toLocaleString()}` : "";
      const count = `${scan.routine_count} object${scan.routine_count === 1 ? "" : "s"}`;
      return `${count} read${when}.${scan.truncated ? " The source holds more: the list is partial." : ""}`;
    }
  }
}

/**
 * Views & procedures: the views, stored procedures and functions read from
 * each source, with the tables each one reads and writes. The definitions are
 * read through the read-only path and analysed as text — never executed
 * (SQL_DEV.md §18). Scanning needs sqldev `run`.
 */
export function RoutinesSection({
  projectId,
  base,
  routines,
  scans,
  canScan,
}: {
  projectId: number;
  base: string;
  routines: SourceRoutine[];
  scans: RoutineScanState[];
  canScan: boolean;
}) {
  const scan = useScanRoutines(projectId);
  const [openRoutine, setOpenRoutine] = useState<SourceRoutine | null>(null);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const toggle = (id: number) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const supported = scans.filter((s) => s.supported);

  return (
    <section aria-labelledby="lineage-routines" className="space-y-3">
      <div>
        <h2 id="lineage-routines" className="text-sm font-semibold text-foreground">
          Views &amp; procedures <span className="font-normal text-muted-foreground">({routines.length})</span>
        </h2>
        <p className="text-xs text-muted-foreground">
          Views, stored procedures and functions read from the sources, with the tables each one reads and writes. Their
          definitions are analysed as text, never executed; dynamic SQL is flagged, not guessed.
        </p>
      </div>

      {supported.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No data source of this project holds views or stored procedures (API sources have none).
        </p>
      ) : (
        <ul className="space-y-1.5">
          {supported.map((s) => {
            const pending = s.status === "queued" || s.status === "running";
            return (
              <li key={s.datasource_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <span className="font-medium text-foreground">{s.datasource}</span>
                <span className={s.status === "failed" ? "text-xs text-error" : "text-xs text-muted-foreground"}>
                  {scanSummary(s)}
                </span>
                {canScan && (
                  <Button
                    variant="secondary"
                    className="px-2 py-1 text-xs"
                    disabled={pending || (scan.isPending && scan.variables === s.datasource_id)}
                    onClick={() => scan.mutate(s.datasource_id)}
                  >
                    {s.status === null ? "Scan" : "Rescan"}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {scan.error && <p className="text-xs text-error">{scan.error.message}</p>}

      {routines.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Object</th>
                <th className="px-3 py-2 font-medium">Data source</th>
                <th className="px-3 py-2 font-medium">Reads</th>
                <th className="px-3 py-2 font-medium">Writes</th>
              </tr>
            </thead>
            <tbody>
              {routines.map((routine) => (
                <tr key={routine.id} className="border-t border-border align-top">
                  <td className="space-y-1 px-3 py-2">
                    <div className="flex items-center gap-2">
                      <StatusPill tone="neutral">{KIND_LABELS[routine.kind] ?? routine.kind}</StatusPill>
                      {routine.table_id !== null ? (
                        <Link
                          href={`${base}/catalog?openTable=${routine.table_id}`}
                          className="font-mono text-xs text-foreground hover:text-primary hover:underline"
                        >
                          {routineLabel(routine)}
                        </Link>
                      ) : (
                        <span className="font-mono text-xs text-foreground">{routineLabel(routine)}</span>
                      )}
                      {/* In the Object cell, not a column of its own: long
                          read/write lists would push a trailing column out of view. */}
                      <Button
                        variant="ghost"
                        className="ml-auto shrink-0 px-2 py-0.5 text-xs"
                        onClick={() => setOpenRoutine(routine)}
                        aria-label={`Definition of ${routineLabel(routine)}`}
                      >
                        Definition
                      </Button>
                    </div>
                    {routine.calls.length > 0 && (
                      <p className="text-[11px] text-muted-foreground">
                        Calls: <span className="font-mono">{routine.calls.join(", ")}</span>
                      </p>
                    )}
                    {routine.warnings.map((warning) => (
                      <p key={warning} className="text-[11px] text-warning">
                        {warning}
                      </p>
                    ))}
                    {routine.column_lineage && (
                      <div>
                        <button
                          type="button"
                          aria-expanded={expanded.has(routine.id)}
                          onClick={() => toggle(routine.id)}
                          className="text-[11px] font-medium text-primary hover:underline"
                        >
                          {expanded.has(routine.id) ? "Hide" : "Show"} column lineage
                          {routine.column_lineage.status === "failed"
                            ? " (unavailable)"
                            : ` (${routine.column_lineage.columns.length})`}
                        </button>
                        {expanded.has(routine.id) && (
                          <div className="mt-1 rounded-md border border-border p-2">
                            <ColumnLineageList
                              columns={routine.column_lineage.columns}
                              meta={routine.column_lineage}
                              catalogBase={`${base}/catalog`}
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{routine.datasource}</td>
                  <td className="px-3 py-2">
                    <TableRefs refs={routine.reads} base={base} empty="Reads no table." />
                  </td>
                  <td className="px-3 py-2">
                    <TableRefs refs={routine.writes} base={base} empty="Writes no table." />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Drawer
        open={openRoutine !== null}
        onOpenChange={(open) => !open && setOpenRoutine(null)}
        title={openRoutine ? routineLabel(openRoutine) : "Definition"}
      >
        {openRoutine && <RoutineDefinition routineId={openRoutine.id} />}
      </Drawer>
    </section>
  );
}

function TableRefs({ refs, base, empty }: { refs: RoutineTableRef[]; base: string; empty: string }) {
  if (refs.length === 0) return <p className="text-xs text-muted-foreground">{empty}</p>;
  const resolved = refs.filter((r) => r.status === "resolved" && r.table_id !== null);
  const unresolved = refs.filter((r) => r.status === "unresolved").map((r) => r.reference);
  const ambiguous = refs.filter((r) => r.status === "ambiguous").map((r) => r.reference);
  return (
    <div className="min-w-[12rem] max-w-[22rem] space-y-1">
      {resolved.length > 0 && (
        <ul className="flex flex-wrap gap-x-3 gap-y-0.5">
          {resolved.map((ref) => (
            <li key={ref.reference}>
              <Link
                href={`${base}/catalog?openTable=${ref.table_id}`}
                title={ref.reference}
                className="break-all font-mono text-xs text-foreground hover:text-primary hover:underline"
              >
                {ref.table}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {(unresolved.length > 0 || ambiguous.length > 0) && (
        <div className="space-y-0.5 text-[11px] text-muted-foreground">
          {unresolved.length > 0 && (
            <p>
              Not in the catalog: <span className="font-mono">{unresolved.join(", ")}</span>
            </p>
          )}
          {ambiguous.length > 0 && (
            <p>
              Matches several catalogued tables: <span className="font-mono">{ambiguous.join(", ")}</span>
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function RoutineDefinition({ routineId }: { routineId: number }) {
  const { data, isLoading, error } = useSourceRoutine(routineId);
  if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (error || !data) {
    return (
      <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load the definition."}</p>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {data.datasource} · read {new Date(data.fetched_at).toLocaleString()} · shown as read, never executed.
      </p>
      {data.definition ? (
        <pre className="overflow-x-auto whitespace-pre rounded-lg border border-border bg-muted p-3 font-mono text-xs text-foreground">
          {data.definition}
        </pre>
      ) : (
        <p className="text-sm text-muted-foreground">
          No definition available (encrypted object, or the connection lacks permission to read it).
        </p>
      )}
    </div>
  );
}
