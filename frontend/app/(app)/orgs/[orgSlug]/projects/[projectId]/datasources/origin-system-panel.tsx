"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { useAssignOriginSystem, useOriginSystemMatch, useOriginSystems, useUnassignOriginSystem } from "@/hooks/useOriginSystems";
import { OriginSystemLogo } from "@/app/(app)/origin-systems/origin-systems-admin";
import type { DataSource } from "@/types/datasource";
import type { OriginSystemMatch } from "@/types/originSystems";

/** Assigning a known source system (SAP B1, Dynamics 365…) to this datasource
 * imports its catalogue documentation from the platform-level reference.
 *
 * Visible to every user who can manage the datasource — only *creating* a
 * reference is super-user work. The picker always previews the match before
 * anything is written, because a wrong pick is easy to make and the warning is
 * the only thing that catches it.
 */
export function OriginSystemPanel({ datasource, projectId }: { datasource: DataSource; projectId: number }) {
  const { data: systems } = useOriginSystems();
  const [selectedId, setSelectedId] = useState<string>("");
  const [result, setResult] = useState<OriginSystemMatch | null>(null);
  const [error, setError] = useState<string | null>(null);

  const assign = useAssignOriginSystem(projectId);
  const unassign = useUnassignOriginSystem(projectId);
  const { data: preview, isFetching: previewing } = useOriginSystemMatch(
    selectedId ? datasource.id : null,
    selectedId ? Number(selectedId) : null
  );

  const assigned = datasource.origin_system
    ? {
        id: datasource.origin_system,
        name: datasource.origin_system_name ?? "",
        hasLogo: datasource.origin_system_has_logo,
      }
    : null;
  const outdated =
    datasource.origin_system !== null &&
    datasource.origin_system_current_version !== null &&
    datasource.origin_system_version !== null &&
    datasource.origin_system_version < datasource.origin_system_current_version;

  const runImport = async (originSystemId: number) => {
    setError(null);
    try {
      const report = await assign.mutateAsync({ datasourceId: datasource.id, originSystemId });
      setResult(report);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to import.");
    }
  };

  return (
    <div className="space-y-3 rounded-lg border border-border p-3">
      <div>
        <p className="text-sm font-medium text-foreground">Origin system</p>
        <p className="text-xs text-muted-foreground">
          If this connection is an install of a known system, its catalogue documentation can be imported
          instead of written from scratch.
        </p>
      </div>

      {assigned && (
        <div className="flex items-center gap-2 rounded-md bg-muted/40 p-2">
          <OriginSystemLogo system={assigned} size={28} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm text-foreground">{assigned.name}</p>
            <p className="text-xs text-muted-foreground">
              Imported from v{datasource.origin_system_version}
              {outdated && ` — the reference is now v${datasource.origin_system_current_version}`}
            </p>
          </div>
          {outdated && (
            <Button
              variant="secondary"
              className="shrink-0 whitespace-nowrap text-xs"
              disabled={assign.isPending}
              onClick={() => runImport(datasource.origin_system as number)}
            >
              {assign.isPending ? "Importing…" : "Re-import"}
            </Button>
          )}
          <Button
            variant="secondary"
            className="shrink-0 whitespace-nowrap text-xs"
            disabled={unassign.isPending}
            onClick={async () => {
              setError(null);
              setResult(null);
              try {
                await unassign.mutateAsync(datasource.id);
              } catch (e) {
                setError(e instanceof Error ? e.message : "Failed to remove.");
              }
            }}
          >
            Remove
          </Button>
        </div>
      )}

      {!assigned && (
        <>
          <Select
            aria-label="Origin system"
            value={selectedId}
            onChange={(e) => {
              setSelectedId(e.target.value);
              setResult(null);
            }}
          >
            <option value="">No origin system</option>
            {(systems ?? []).map((system) => (
              <option key={system.id} value={system.id}>
                {system.name} ({system.table_count} tables)
              </option>
            ))}
          </Select>

          {previewing && <p className="text-xs text-muted-foreground">Comparing…</p>}
          {preview && !result && <MatchSummary report={preview} />}

          {selectedId && (
            <Button
              className="w-full"
              disabled={assign.isPending || previewing}
              onClick={() => runImport(Number(selectedId))}
            >
              {assign.isPending ? "Importing…" : "Import documentation"}
            </Button>
          )}
        </>
      )}

      {result && (
        <div className="space-y-2">
          <MatchSummary report={result} />
          <p className="text-xs text-foreground">
            Imported into {result.tables_written} table{result.tables_written === 1 ? "" : "s"} and{" "}
            {result.columns_written} column{result.columns_written === 1 ? "" : "s"}. The text lands in the
            AI-suggested field — your own descriptions are untouched, and each suggestion is still yours to
            accept.
          </p>
        </div>
      )}

      {error && <p className="text-xs text-error">{error}</p>}
    </div>
  );
}

function MatchSummary({ report }: { report: OriginSystemMatch }) {
  return (
    <div className="space-y-1 text-xs">
      <p className="text-muted-foreground">
        {report.matched_tables}/{report.datasource_tables} tables matched ({report.table_match_percent}%),{" "}
        {report.matched_columns}/{report.datasource_columns} columns.
      </p>
      {report.warning && (
        <div className="rounded-md border border-warning/30 bg-warning/5 p-2 text-warning">
          <p className="font-medium">Check the origin system</p>
          <p>{report.warning}</p>
          {report.schema_mismatches.length > 0 && (
            <p className="mt-1 opacity-80">
              e.g. {report.schema_mismatches[0].table} exists in the reference under{" "}
              {report.schema_mismatches[0].reference_schema}.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
