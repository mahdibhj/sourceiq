"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  useApproveAllDescriptions,
  useDatasourceDashboard,
  usePendingDescriptions,
  useTriggerNarrateDatasource,
  useTriggerNarrateDatasourceColumns,
  useTriggerNarrateTables,
  useTriggerProfileAll,
  useUpdateDatasourceDescription,
} from "@/hooks/useCatalog";
import { AiDescriptionPanel } from "./ai-description-panel";
import { DeleteSmallTablesDialog } from "./delete-small-tables-dialog";
import { DocumentationPanel } from "./documentation-panel";
import { PendingDescriptionsDialog } from "./pending-descriptions-dialog";

// Bulk operations (profiling, AI description) can touch many tables — poll the
// dashboard for a while afterward so the counts actually reflect completion
// instead of the queued-not-finished state.
const POLL_INTERVAL_MS = 2000;
const POLL_DURATION_MS = 30000;

export function DatasourceDashboardTab({ datasourceId }: { datasourceId: number }) {
  const [polling, setPolling] = useState(false);
  const { data: dashboard, isLoading, error } = useDatasourceDashboard(datasourceId, {
    refetchInterval: polling ? POLL_INTERVAL_MS : false,
  });
  const profileAll = useTriggerProfileAll(datasourceId);
  const narrateDatasource = useTriggerNarrateDatasource(datasourceId);
  const narrateTables = useTriggerNarrateTables(datasourceId);
  const narrateColumns = useTriggerNarrateDatasourceColumns(datasourceId);
  const updateDescription = useUpdateDatasourceDescription(datasourceId);
  const approveAll = useApproveAllDescriptions(datasourceId);
  const [actionError, setActionError] = useState<string | null>(null);
  const [lastQueuedMessage, setLastQueuedMessage] = useState<string | null>(null);
  const [forceRedescribe, setForceRedescribe] = useState(false);
  const [pendingOpen, setPendingOpen] = useState(false);
  const [deleteSmallTablesOpen, setDeleteSmallTablesOpen] = useState(false);
  const { data: pending } = usePendingDescriptions(datasourceId, {
    refetchInterval: polling ? POLL_INTERVAL_MS : false,
  });
  const pendingCount = (pending?.tables.length ?? 0) + (pending?.columns.length ?? 0);

  const startPolling = () => {
    setPolling(true);
    setTimeout(() => setPolling(false), POLL_DURATION_MS);
  };

  const handleProfileAll = async (scope: "all" | "unprofiled") => {
    setActionError(null);
    setLastQueuedMessage(null);
    try {
      const result = await profileAll.mutateAsync(scope);
      setLastQueuedMessage(`Queued ${result.count} table${result.count === 1 ? "" : "s"} for profiling…`);
      startPolling();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger profiling.");
    }
  };

  const handleSmallTablesDeleted = (count: number) => {
    setLastQueuedMessage(`Deleted ${count} table${count === 1 ? "" : "s"}.`);
  };

  const handleNarrateTables = async () => {
    setActionError(null);
    setLastQueuedMessage(null);
    try {
      const result = await narrateTables.mutateAsync(forceRedescribe);
      setLastQueuedMessage(`Queued AI description for ${result.count} table${result.count === 1 ? "" : "s"}…`);
      startPolling();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger AI description.");
    }
  };

  const handleApproveAll = async () => {
    setActionError(null);
    setLastQueuedMessage(null);
    try {
      const result = await approveAll.mutateAsync();
      setLastQueuedMessage(
        `Approved ${result.tables} table description${result.tables === 1 ? "" : "s"} and ${result.columns} column description${result.columns === 1 ? "" : "s"}.`
      );
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to approve all AI descriptions.");
    }
  };

  const handleNarrateColumns = async () => {
    setActionError(null);
    setLastQueuedMessage(null);
    try {
      const result = await narrateColumns.mutateAsync(forceRedescribe);
      setLastQueuedMessage(
        `Queued AI description for columns in ${result.count} table${result.count === 1 ? "" : "s"}…`
      );
      startPolling();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger AI description.");
    }
  };

  const handleAcceptDescription = async () => {
    if (!dashboard) return;
    setActionError(null);
    try {
      await updateDescription.mutateAsync({ description: dashboard.ai_description, description_source: "generated" });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to accept description.");
    }
  };

  const handleRegenerateDescription = async () => {
    setActionError(null);
    try {
      await narrateDatasource.mutateAsync();
      startPolling();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger AI description.");
    }
  };

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !dashboard) {
    return (
      <p className="p-4 text-sm text-error">
        {error instanceof Error ? error.message : "Failed to load dashboard."}
      </p>
    );
  }

  return (
    <div className="flex-1 space-y-6 overflow-y-auto p-4">
      {actionError && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {actionError}
        </div>
      )}

      <div className="space-y-2">
        <h2 className="text-sm font-medium text-foreground">Description</h2>
        {dashboard.description && <p className="text-sm text-muted-foreground">{dashboard.description}</p>}
        <AiDescriptionPanel
          aiDescription={dashboard.ai_description}
          onAccept={handleAcceptDescription}
          onRegenerate={handleRegenerateDescription}
          isAccepting={updateDescription.isPending}
          isRegenerating={narrateDatasource.isPending || polling}
          generateLabel="Describe datasource"
          regenerateLabel="Describe datasource again"
        />
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
        <StatTile label="Schemas" value={dashboard.schema_count} />
        <StatTile label="Tables in source" value={dashboard.total_tables_in_source} />
        <StatTile label="Introspected tables" value={dashboard.introspected_table_count} />
        <StatTile label="Profiled tables" value={dashboard.profiled_table_count} />
        <StatTile label="Not yet profiled" value={dashboard.not_profiled_table_count} />
        <StatTile label="Empty tables (0 rows)" value={dashboard.empty_table_count} />
        <StatTile label="Tables described (AI)" value={dashboard.narrated_table_count} />
        <StatTile label="Columns described (AI)" value={dashboard.narrated_column_count} />
        <StatTile label="Total columns" value={dashboard.total_column_count} />
        <StatTile label="100% null columns" value={dashboard.fully_null_column_count} />
        <StatTile label="Relations detected" value={dashboard.relations_total} />
        <StatTile label="Relations acknowledged" value={dashboard.relations_acknowledged} />
        <StatTile label="Relations pending review" value={dashboard.relations_pending} />
      </div>

      {dashboard.schema_preview_error && (
        <p className="text-xs text-muted-foreground">
          Couldn&apos;t read live schema/table counts from the source ({dashboard.schema_preview_error}) — the
          introspected/profiled counts above are still accurate.
        </p>
      )}

      <div className="space-y-2">
        <h2 className="text-sm font-medium text-foreground">Profiling</h2>
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={() => handleProfileAll("all")} disabled={profileAll.isPending || polling}>
            {profileAll.isPending ? "Queuing…" : "Run profiling for all tables"}
          </Button>
          <Button
            variant="secondary"
            onClick={() => handleProfileAll("unprofiled")}
            disabled={profileAll.isPending || polling}
          >
            {profileAll.isPending ? "Queuing…" : "Run profiling for non-profiled tables"}
          </Button>
          <Button variant="destructive" onClick={() => setDeleteSmallTablesOpen(true)}>
            Delete tables with few rows…
          </Button>
        </div>
      </div>

      <div className="space-y-2">
        <h2 className="text-sm font-medium text-foreground">AI Documentation</h2>
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <input type="checkbox" checked={forceRedescribe} onChange={(e) => setForceRedescribe(e.target.checked)} />
          Redescribe everything (otherwise skips tables/columns already described)
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={handleNarrateTables} disabled={narrateTables.isPending || polling}>
            {narrateTables.isPending ? "Queuing…" : "Describe all tables"}
          </Button>
          <Button variant="secondary" onClick={handleNarrateColumns} disabled={narrateColumns.isPending || polling}>
            {narrateColumns.isPending ? "Queuing…" : "Describe all tables' columns"}
          </Button>
          {pendingCount > 0 && (
            <Button variant="secondary" onClick={() => setPendingOpen(true)}>
              Pending AI Descriptions ({pendingCount})
            </Button>
          )}
          {pendingCount > 0 && (
            <Button variant="secondary" onClick={handleApproveAll} disabled={approveAll.isPending}>
              {approveAll.isPending ? "Approving…" : "Approve all AI descriptions"}
            </Button>
          )}
        </div>
      </div>

      {lastQueuedMessage && <p className="text-xs text-muted-foreground">{lastQueuedMessage}</p>}

      <PendingDescriptionsDialog
        open={pendingOpen}
        onOpenChange={setPendingOpen}
        tableItems={pending?.tables ?? []}
        columnItems={pending?.columns ?? []}
        polling={polling}
        onStartPolling={startPolling}
      />

      <DeleteSmallTablesDialog
        open={deleteSmallTablesOpen}
        onOpenChange={setDeleteSmallTablesOpen}
        datasourceId={datasourceId}
        onDeleted={handleSmallTablesDeleted}
      />

      <div className="border-t border-border pt-4">
        <DocumentationPanel datasourceId={datasourceId} />
      </div>
    </div>
  );
}

function StatTile({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="rounded-lg border border-border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-lg font-semibold text-foreground">{value ?? "—"}</p>
    </div>
  );
}
