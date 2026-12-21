"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { Tabs } from "@/components/ui/tabs";
import {
  useTable,
  useTriggerNarrateTable,
  useTriggerNarrateTableColumns,
  useTriggerProfile,
  useUpdateTable,
} from "@/hooks/useCatalog";
import { useTableInsights } from "@/hooks/useKnowledge";
import type {
  DocumentationStatus,
  DsTable,
  Freshness,
  PendingColumnItem,
  PendingTableItem,
  TableRole,
} from "@/types/catalog";
import { AiDescriptionPanel } from "./ai-description-panel";
import { ColumnsTable } from "./columns-table";
import { PendingDescriptionsDialog } from "./pending-descriptions-dialog";
import { RelationsPanel } from "./relations-panel";

const READINESS_TONE: Record<DocumentationStatus, "neutral" | "warning" | "success"> = {
  not_started: "neutral",
  draft: "warning",
  ready: "success",
};

// Profiling is async (Celery) — the trigger only confirms the task was queued, not
// that it finished, so poll for a bit afterward instead of relying on one refetch
// that likely races ahead of the task.
const POLL_INTERVAL_MS = 2000;
const POLL_DURATION_MS = 20000;

export function TableDetailTab({ tableId }: { tableId: number }) {
  const [polling, setPolling] = useState(false);
  const {
    data: table,
    isLoading,
    error,
  } = useTable(tableId, { refetchInterval: polling ? POLL_INTERVAL_MS : false });

  if (isLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !table) {
    return (
      <p className="p-4 text-sm text-error">{error instanceof Error ? error.message : "Failed to load table."}</p>
    );
  }

  const startPolling = () => {
    setPolling(true);
    setTimeout(() => setPolling(false), POLL_DURATION_MS);
  };

  return (
    <div className="flex-1 space-y-6 overflow-y-auto p-4">
      <TableHeader table={table} />
      <Tabs
        tabs={[
          {
            value: "overview",
            label: "Overview",
            content: <OverviewPanel table={table} polling={polling} onStartPolling={startPolling} />,
          },
          {
            value: "columns",
            label: "Columns",
            content: (
              <ColumnsTable
                tableId={table.id}
                columns={table.columns}
                polling={polling}
                onStartPolling={startPolling}
              />
            ),
          },
          {
            value: "relations",
            label: "Relations",
            content: <RelationsPanel tableId={table.id} datasourceId={table.datasource} columns={table.columns} />,
          },
        ]}
      />
    </div>
  );
}

function TableHeader({ table }: { table: DsTable }) {
  const basis = table.profiling_data?.sample_basis;
  const source = table.api_source;
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <h2 className="text-lg font-semibold text-foreground">
          {table.schema_name}.{table.table_name}
        </h2>
        <p className="text-sm text-muted-foreground">
          {table.row_count !== null ? `${table.row_count.toLocaleString()} rows` : "Not profiled yet"}
        </p>
        {source && (
          <p className="text-xs text-muted-foreground">
            From the API endpoint <span className="font-mono">{source.path}</span>
            {source.parent && (
              <>
                {" "}
                — the <span className="font-mono">{source.json_path}</span> list inside {source.parent}
              </>
            )}
          </p>
        )}
      </div>
      <div className="flex items-center gap-2">
        <StatusPill tone={READINESS_TONE[table.documentation_status]}>{table.documentation_status.replace("_", " ")}</StatusPill>
        {table.is_documented && <StatusPill tone="success">documented</StatusPill>}
        {/* Column statistics of an API table describe a sample, not every row. */}
        {basis && !basis.complete && (
          <span title="Profiled on a sample of the API's records: counts and distinct values describe the sample.">
            <StatusPill tone="warning">sampled · {basis.records.toLocaleString()} records</StatusPill>
          </span>
        )}
      </div>
    </div>
  );
}

function OverviewPanel({
  table,
  polling,
  onStartPolling,
}: {
  table: DsTable;
  polling: boolean;
  onStartPolling: () => void;
}) {
  const updateTable = useUpdateTable(table.id);
  const triggerProfile = useTriggerProfile(table.id);
  const narrateTable = useTriggerNarrateTable(table.id);
  const narrateColumns = useTriggerNarrateTableColumns(table.id);
  const [form, setForm] = useState({
    description: table.description,
    grain: table.grain,
    business_entity: table.business_entity,
    table_role: table.table_role,
    freshness: table.freshness,
  });
  const [error, setError] = useState<string | null>(null);
  const [pendingOpen, setPendingOpen] = useState(false);

  const pendingTableItems: PendingTableItem[] =
    table.ai_description && !table.description
      ? [
          {
            id: table.id,
            schema_name: table.schema_name,
            table_name: table.table_name,
            ai_description: table.ai_description,
          },
        ]
      : [];
  const pendingColumnItems: PendingColumnItem[] = table.columns
    .filter((c) => c.ai_description && !c.description)
    .map((c) => ({
      id: c.id,
      ds_table: table.id,
      schema_name: table.schema_name,
      table_name: table.table_name,
      name: c.name,
      ai_description: c.ai_description,
    }));
  const pendingCount = pendingTableItems.length + pendingColumnItems.length;

  const handleSave = async () => {
    setError(null);
    try {
      await updateTable.mutateAsync({ ...form, description_source: "manual" });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save.");
    }
  };

  const handleProfile = async () => {
    setError(null);
    try {
      await triggerProfile.mutateAsync();
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger profiling.");
    }
  };

  const handleAcceptDescription = async () => {
    setError(null);
    try {
      await updateTable.mutateAsync({ description: table.ai_description, description_source: "generated" });
      setForm((p) => ({ ...p, description: table.ai_description }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to accept description.");
    }
  };

  const handleNarrateTable = async () => {
    setError(null);
    try {
      await narrateTable.mutateAsync();
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger AI description.");
    }
  };

  const handleNarrateColumns = async () => {
    setError(null);
    try {
      await narrateColumns.mutateAsync();
      onStartPolling();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to trigger AI description for columns.");
    }
  };

  return (
    <div className="max-w-2xl space-y-4">
      {error && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {error}
        </div>
      )}

      <div className="space-y-1">
        <label htmlFor="grain" className="text-sm font-medium text-foreground">
          Grain
        </label>
        <Input
          id="grain"
          placeholder="One row per…"
          value={form.grain}
          onChange={(e) => setForm((p) => ({ ...p, grain: e.target.value }))}
        />
      </div>

      <div className="space-y-1">
        <label htmlFor="business-entity" className="text-sm font-medium text-foreground">
          Business entity
        </label>
        <Input
          id="business-entity"
          value={form.business_entity}
          onChange={(e) => setForm((p) => ({ ...p, business_entity: e.target.value }))}
        />
      </div>

      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-1">
          <label htmlFor="table-role" className="text-sm font-medium text-foreground">
            Table role
          </label>
          <Select
            id="table-role"
            value={form.table_role}
            onChange={(e) => setForm((p) => ({ ...p, table_role: e.target.value as TableRole }))}
          >
            <option value="unknown">Unknown</option>
            <option value="transaction">Transaction</option>
            <option value="event_log">Event log</option>
            <option value="snapshot">Snapshot</option>
            <option value="reference">Reference</option>
            <option value="bridge">Bridge</option>
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="freshness" className="text-sm font-medium text-foreground">
            Freshness
          </label>
          <Select
            id="freshness"
            value={form.freshness}
            onChange={(e) => setForm((p) => ({ ...p, freshness: e.target.value as Freshness }))}
          >
            <option value="unknown">Unknown</option>
            <option value="real_time">Real time</option>
            <option value="hourly">Hourly</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="static">Static</option>
          </Select>
        </div>
      </div>

      <div className="space-y-1">
        <label htmlFor="description" className="text-sm font-medium text-foreground">
          Description
        </label>
        <textarea
          id="description"
          rows={3}
          value={form.description}
          onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))}
          className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
        />
        <AiDescriptionPanel
          aiDescription={table.ai_description}
          onAccept={handleAcceptDescription}
          onRegenerate={handleNarrateTable}
          isAccepting={updateTable.isPending}
          isRegenerating={narrateTable.isPending || polling}
          generateLabel="Describe table"
          regenerateLabel="Describe table again"
        />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={handleSave} disabled={updateTable.isPending}>
          {updateTable.isPending ? "Saving…" : "Save changes"}
        </Button>
        <Button variant="secondary" onClick={handleProfile} disabled={triggerProfile.isPending || polling}>
          {triggerProfile.isPending ? "Queuing…" : polling ? "Profiling…" : "Run profiling"}
        </Button>
        <Button variant="secondary" onClick={handleNarrateColumns} disabled={narrateColumns.isPending || polling}>
          {narrateColumns.isPending ? "Queuing…" : "Describe all columns"}
        </Button>
        {pendingCount > 0 && (
          <Button variant="secondary" onClick={() => setPendingOpen(true)}>
            Pending AI Descriptions ({pendingCount})
          </Button>
        )}
        {polling && (
          <span className="text-xs text-muted-foreground">Waiting for background task to finish…</span>
        )}
      </div>

      {table.readiness.checks && (
        <div className="rounded-lg border border-border p-3 text-xs text-muted-foreground">
          <p className="mb-1 font-medium text-foreground">Readiness checklist</p>
          <ReadinessCheck label="Grain defined" pass={table.readiness.checks.has_grain} />
          <ReadinessCheck label="Business key identified" pass={table.readiness.checks.has_business_key} />
          <ReadinessCheck label="Relations acknowledged" pass={table.readiness.checks.relations_acknowledged} />
        </div>
      )}

      <TableDocInsights tableId={table.id} />

      <PendingDescriptionsDialog
        open={pendingOpen}
        onOpenChange={setPendingOpen}
        tableItems={pendingTableItems}
        columnItems={pendingColumnItems}
        polling={polling}
        onStartPolling={onStartPolling}
      />
    </div>
  );
}

/** What the client's own documentation says about this table — the same
 * insights the Schema Narrator was given when it drafted the description
 * above, so a reviewer can see what shaped it (DATASOURCE_KNOWLEDGE.md). */
function TableDocInsights({ tableId }: { tableId: number }) {
  const { data: insights } = useTableInsights(tableId);
  const [open, setOpen] = useState(false);

  if (!insights?.length) return null;

  return (
    <div className="rounded-lg border border-border p-3 text-xs">
      <button
        type="button"
        className="font-medium text-foreground hover:underline"
        onClick={() => setOpen((value) => !value)}
      >
        {insights.length} documented insight{insights.length === 1 ? "" : "s"} from client documentation
        {open ? " ▴" : " ▾"}
      </button>
      {open && (
        <ul className="mt-2 space-y-2">
          {insights.map((insight) => (
            <li key={insight.id} className="border-l-2 border-border pl-2">
              <p className="text-foreground">{insight.statement}</p>
              <p className="text-muted-foreground">
                {insight.document_title}
                {insight.page_ref ? `, ${insight.page_ref}` : ""} ·{" "}
                {insight.status === "accepted" ? "validated" : "unverified"}
              </p>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ReadinessCheck({ label, pass }: { label: string; pass: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span className={pass ? "text-success" : "text-muted-foreground"}>{pass ? "✓" : "○"}</span>
      <span>{label}</span>
    </div>
  );
}
