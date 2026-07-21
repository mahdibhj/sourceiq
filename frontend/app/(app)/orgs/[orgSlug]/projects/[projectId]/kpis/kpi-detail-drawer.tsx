"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useDatasources, useTable, useTables } from "@/hooks/useCatalog";
import {
  useAddLineage,
  useArchiveKpi,
  useDeleteLineage,
  useKpi,
  useKpiDomains,
  useLineageSuggestions,
  useResolveDuplicate,
  useUpdateKpi,
} from "@/hooks/useKpis";
import type { KpiMetricLineage, KpiStatus, LineageAggregation, LineageRole } from "@/types/kpis";

const STATUSES: KpiStatus[] = ["draft", "validated", "rejected"];

// Read-only sanity-check preview (KPI_PROCESSING.md) — makes drift between
// the human-written "Formula" and what's actually linked visually obvious,
// without trying to parse/validate the free-text formula itself.
function computedFromPreview(lineage: KpiMetricLineage[]): string | null {
  if (lineage.length === 0) return null;
  const byRole = (role: string) => lineage.filter((l) => l.role === role);
  const fmt = (l: KpiMetricLineage) =>
    l.aggregation !== "none" ? `${l.aggregation.toUpperCase()}(${l.ds_column_name})` : l.ds_column_name;

  const numerators = byRole("numerator").map(fmt);
  const denominators = byRole("denominator").map(fmt);
  const filters = byRole("filter").map(fmt);
  const groupings = byRole("grouping").map((l) => l.ds_column_name);

  if (numerators.length === 0 && denominators.length === 0 && filters.length === 0 && groupings.length === 0) {
    return null;
  }

  let expr = numerators.join(" + ") || (denominators.length > 0 ? "?" : "");
  if (denominators.length > 0) expr += ` ÷ (${denominators.join(" + ")})`;
  if (filters.length > 0) expr += `${expr ? " " : ""}where ${filters.join(", ")}`;
  if (groupings.length > 0) expr += `${expr ? " " : ""}grouped by ${groupings.join(", ")}`;
  return expr || null;
}

export function KpiDetailDrawer({
  kpiId,
  projectId,
  open,
  onOpenChange,
}: {
  kpiId: number;
  projectId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { data: kpi, isLoading, error } = useKpi(kpiId);
  const { data: domains } = useKpiDomains();
  const updateKpi = useUpdateKpi(kpiId, projectId);
  const resolveDuplicate = useResolveDuplicate(projectId);
  const archiveKpi = useArchiveKpi(projectId);
  const [form, setForm] = useState<{
    name: string;
    description: string;
    formula: string;
    granularity: string;
    domain: number;
  } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!kpi) return;
    setForm({
      name: kpi.name,
      description: kpi.description,
      formula: kpi.formula ?? "",
      granularity: kpi.granularity ?? "",
      domain: kpi.domain,
    });
    // Only re-sync when a different KPI loads, not on every refetch — otherwise
    // an in-progress edit would get clobbered the moment a mutation invalidates
    // the query.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kpi?.id]);

  const handleSave = async () => {
    if (!form) return;
    setActionError(null);
    try {
      await updateKpi.mutateAsync(form);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to save.");
    }
  };

  const handleStatusChange = async (status: KpiStatus) => {
    setActionError(null);
    try {
      await updateKpi.mutateAsync({ status });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to change status.");
    }
  };

  const handleResolveDuplicate = async (action: "accept_new" | "merge" | "discard") => {
    setActionError(null);
    try {
      await resolveDuplicate.mutateAsync({ kpiId, action });
      if (action !== "accept_new") onOpenChange(false);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to resolve duplicate.");
    }
  };

  const handleArchive = async () => {
    setActionError(null);
    try {
      await archiveKpi.mutateAsync(kpiId);
      onOpenChange(false);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to archive KPI.");
    }
  };

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title={kpi?.name ?? "KPI"}>
      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {error && <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load."}</p>}

      {kpi && form && (
        <div className="space-y-4">
          {actionError && <p className="text-sm text-error">{actionError}</p>}

          {kpi.duplicate_of && (
            <div className="rounded-lg border border-warning/30 bg-warning/10 p-3 text-sm">
              <p className="mb-2 text-foreground">
                Possible duplicate of <span className="font-medium">{kpi.duplicate_of_name}</span>.
              </p>
              <div className="flex gap-2">
                <Button variant="secondary" onClick={() => handleResolveDuplicate("accept_new")}>
                  Accept as new
                </Button>
                <Button variant="secondary" onClick={() => handleResolveDuplicate("merge")}>
                  Merge into existing
                </Button>
                <Button variant="destructive" onClick={() => handleResolveDuplicate("discard")}>
                  Discard
                </Button>
              </div>
            </div>
          )}

          {kpi.source_excerpt && (
            <div className="rounded-lg border border-border p-3 text-xs text-muted-foreground">
              <p className="mb-1 font-medium text-foreground">
                Sourced from {kpi.doc_resource_title ?? "a document"}
              </p>
              <p className="italic">&ldquo;{kpi.source_excerpt}&rdquo;</p>
            </div>
          )}

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Name</label>
            <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Domain</label>
            <Select
              value={form.domain}
              onChange={(e) => setForm({ ...form, domain: Number(e.target.value) })}
            >
              {(domains ?? []).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </div>

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Description</label>
            <textarea
              rows={2}
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Formula</label>
            <textarea
              rows={2}
              value={form.formula}
              onChange={(e) => setForm({ ...form, formula: e.target.value })}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>

          {computedFromPreview(kpi.lineage) && (
            <p className="text-xs text-muted-foreground">
              Computed from: <span className="font-mono">{computedFromPreview(kpi.lineage)}</span>
            </p>
          )}

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Granularity</label>
            <Input value={form.granularity} onChange={(e) => setForm({ ...form, granularity: e.target.value })} />
          </div>

          <Button onClick={handleSave} disabled={updateKpi.isPending}>
            {updateKpi.isPending ? "Saving…" : "Save changes"}
          </Button>

          <LineageSection kpiId={kpiId} projectId={projectId} lineage={kpi.lineage} />

          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">Status</label>
            <div className="flex gap-1">
              {STATUSES.map((s) => {
                const disabled = s === "validated" && kpi.lineage.length === 0;
                return (
                  <button
                    key={s}
                    type="button"
                    disabled={disabled}
                    title={disabled ? "Link at least one column first" : undefined}
                    onClick={() => handleStatusChange(s)}
                    className={
                      "rounded-md px-3 py-1 text-sm capitalize transition-colors " +
                      (kpi.status === s
                        ? "bg-primary text-primary-foreground"
                        : disabled
                          ? "cursor-not-allowed bg-muted text-muted-foreground/50"
                          : "bg-muted text-muted-foreground hover:bg-muted/70")
                    }
                  >
                    {s}
                  </button>
                );
              })}
            </div>
          </div>

          <p className="text-xs text-muted-foreground">
            Created {new Date(kpi.created_at).toLocaleString()} · Updated {new Date(kpi.updated_at).toLocaleString()}
          </p>

          <Button variant="secondary" className="text-error" onClick={handleArchive} disabled={archiveKpi.isPending}>
            {archiveKpi.isPending ? "Archiving…" : "Archive KPI"}
          </Button>
        </div>
      )}
    </Drawer>
  );
}

function LineageSection({
  kpiId,
  projectId,
  lineage,
}: {
  kpiId: number;
  projectId: number;
  lineage: { id: number; ds_column_name: string; role: string; aggregation: string }[];
}) {
  const suggestLineage = useLineageSuggestions(kpiId);
  const addLineage = useAddLineage(kpiId, projectId);
  const deleteLineage = useDeleteLineage(kpiId, projectId);
  const [error, setError] = useState<string | null>(null);
  const [manualOpen, setManualOpen] = useState(false);

  const handleSuggest = async () => {
    setError(null);
    try {
      await suggestLineage.mutateAsync(undefined);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to get suggestions.");
    }
  };

  const handleAcceptSuggestion = async (
    ds_column: number,
    role: string,
    aggregation: string
  ) => {
    setError(null);
    try {
      await addLineage.mutateAsync([{ ds_column, role, aggregation }]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to add lineage.");
    }
  };

  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <h3 className="text-sm font-medium text-foreground">Lineage</h3>
      {error && <p className="text-sm text-error">{error}</p>}

      {lineage.length === 0 ? (
        <p className="text-xs text-muted-foreground">No columns linked yet.</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {lineage.map((row) => (
            <li key={row.id} className="flex items-center justify-between">
              <span className="font-mono text-xs text-foreground">
                {row.ds_column_name} · {row.role} · {row.aggregation}
              </span>
              <button
                type="button"
                onClick={() => deleteLineage.mutate(row.id)}
                className="text-xs text-error hover:underline"
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex gap-2">
        <Button variant="secondary" onClick={handleSuggest} disabled={suggestLineage.isPending}>
          {suggestLineage.isPending ? "Thinking…" : "Suggest with AI"}
        </Button>
        <Button variant="secondary" onClick={() => setManualOpen((v) => !v)}>
          Add column manually
        </Button>
      </div>

      {suggestLineage.data && (
        <div className="space-y-1 rounded-lg border border-border bg-muted/30 p-2">
          {suggestLineage.data.lineage.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              {suggestLineage.data.insufficient_data_reason ?? "No suggestions found."}
            </p>
          ) : (
            suggestLineage.data.lineage.map((s) => (
              <div key={`${s.ds_column}-${s.role}`} className="flex items-center justify-between text-xs">
                <span className="font-mono text-foreground">
                  {s.ds_column_name} · {s.role} · {s.aggregation}
                </span>
                <Button
                  variant="secondary"
                  onClick={() => handleAcceptSuggestion(s.ds_column, s.role, s.aggregation)}
                  disabled={addLineage.isPending}
                >
                  Add
                </Button>
              </div>
            ))
          )}
        </div>
      )}

      {manualOpen && (
        <ManualLineagePicker
          projectId={projectId}
          onAdd={async (ds_column, role, aggregation) => {
            setError(null);
            try {
              await addLineage.mutateAsync([{ ds_column, role, aggregation }]);
            } catch (e) {
              setError(e instanceof Error ? e.message : "Failed to add lineage.");
            }
          }}
        />
      )}
    </div>
  );
}

const ROLES: LineageRole[] = ["numerator", "denominator", "filter", "grouping"];
const AGGREGATIONS: LineageAggregation[] = ["sum", "avg", "count", "count_distinct", "min", "max", "none"];

function ManualLineagePicker({
  projectId,
  onAdd,
}: {
  projectId: number;
  onAdd: (ds_column: number, role: string, aggregation: string) => Promise<void>;
}) {
  const { data: datasources } = useDatasources(projectId);
  const [datasourceId, setDatasourceId] = useState<number | null>(null);
  const { data: tables } = useTables(datasourceId ?? 0, { enabled: datasourceId !== null });
  const [tableId, setTableId] = useState<number | null>(null);
  const { data: table } = useTable(tableId);
  const [columnId, setColumnId] = useState<number | null>(null);
  const [role, setRole] = useState<LineageRole>("numerator");
  const [aggregation, setAggregation] = useState<LineageAggregation>("sum");

  return (
    <div className="space-y-2 rounded-lg border border-dashed border-border p-2 text-xs">
      <Select
        value={datasourceId ?? ""}
        onChange={(e) => {
          setDatasourceId(e.target.value ? Number(e.target.value) : null);
          setTableId(null);
          setColumnId(null);
        }}
      >
        <option value="">Select a datasource…</option>
        {(datasources ?? []).map((ds) => (
          <option key={ds.id} value={ds.id}>
            {ds.name}
          </option>
        ))}
      </Select>
      {datasourceId !== null && (
        <Select
          value={tableId ?? ""}
          onChange={(e) => {
            setTableId(e.target.value ? Number(e.target.value) : null);
            setColumnId(null);
          }}
        >
          <option value="">Select a table…</option>
          {(tables ?? []).map((t) => (
            <option key={t.id} value={t.id}>
              {t.schema_name}.{t.table_name}
            </option>
          ))}
        </Select>
      )}
      {tableId !== null && table && (
        <Select value={columnId ?? ""} onChange={(e) => setColumnId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Select a column…</option>
          {table.columns.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      )}
      {columnId !== null && (
        <div className="flex flex-wrap items-center gap-2">
          <Select value={role} onChange={(e) => setRole(e.target.value as LineageRole)}>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </Select>
          <Select value={aggregation} onChange={(e) => setAggregation(e.target.value as LineageAggregation)}>
            {AGGREGATIONS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </Select>
          <Button onClick={() => columnId && onAdd(columnId, role, aggregation)}>Add</Button>
        </div>
      )}
    </div>
  );
}
