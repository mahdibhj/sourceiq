"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SortableRow, SortableRows } from "@/components/ui/sortable-row";
import { SortableTabs } from "@/components/ui/sortable-tabs";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useArchiveKpi, useCreateKpi, useKpiDomains, useKpis, useUnarchiveKpi } from "@/hooks/useKpis";
import { useSaveUiOrder, useUiOrder } from "@/hooks/useUiOrder";
import { mergeOrder } from "@/lib/utils/mergeOrder";
import type { KpiStatus, ProjectKpiSummary } from "@/types/kpis";
import { KpiDetailDrawer } from "./kpi-detail-drawer";

const STATUS_TONE: Record<KpiStatus, "neutral" | "warning" | "success"> = {
  draft: "warning",
  validated: "success",
  rejected: "neutral",
};

type View = "active" | "archived";

type KpiSortKey = "name" | "formula" | "granularity" | "status" | "lineage_count";

const KPI_SORT_ACCESSORS = {
  name: (k: ProjectKpiSummary) => k.name,
  formula: (k: ProjectKpiSummary) => k.formula,
  granularity: (k: ProjectKpiSummary) => k.granularity,
  status: (k: ProjectKpiSummary) => k.status,
  // "⚠ not linked" is 0 linked, so the number sorts the column the way the
  // cell reads: unlinked KPIs first ascending, best-covered first descending.
  lineage_count: (k: ProjectKpiSummary) => k.lineage_count,
};

type ArchivedSortKey = "name" | "domain" | "status" | "archived_at";

export function KpisExplorer({ orgSlug, projectId }: { orgSlug: string; projectId: number }) {
  const searchParams = useSearchParams();
  const [view, setView] = useState<View>("active");
  const { data: domains, isLoading: domainsLoading } = useKpiDomains();
  const { data: kpis, isLoading: kpisLoading, error } = useKpis(projectId, { archived: view === "archived" });
  const domainOrderQuery = useUiOrder(projectId, "kpi_domains");
  const saveDomainOrder = useSaveUiOrder(projectId, "kpi_domains");
  const [newKpiOpen, setNewKpiOpen] = useState(false);
  const [selectedKpiId, setSelectedKpiId] = useState<number | null>(null);
  const archiveKpi = useArchiveKpi(projectId);
  const unarchiveKpi = useUnarchiveKpi(projectId);
  const [actionError, setActionError] = useState<string | null>(null);

  // Deep-link support for AI Logs' "Scope" links (?openKpi=<kpiId>) — selection
  // here is local useState, not a route, so a fresh browser tab needs this to
  // land on the right KPI's detail drawer.
  useEffect(() => {
    const kpiId = searchParams.get("openKpi");
    if (kpiId) setSelectedKpiId(Number(kpiId));
  }, [searchParams]);

  const validatedCount = kpis?.filter((k) => k.status === "validated").length ?? 0;

  const handleArchive = async (kpiId: number) => {
    setActionError(null);
    try {
      await archiveKpi.mutateAsync(kpiId);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to archive KPI.");
    }
  };

  const handleUnarchive = async (kpiId: number) => {
    setActionError(null);
    try {
      await unarchiveKpi.mutateAsync(kpiId);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to unarchive KPI.");
    }
  };

  if (domainsLoading || kpisLoading) return <p className="p-4 text-sm text-muted-foreground">Loading…</p>;
  if (error || !domains || !kpis) {
    return (
      <p className="p-4 text-sm text-error">{error instanceof Error ? error.message : "Failed to load KPIs."}</p>
    );
  }

  const effectiveDomainOrder = mergeOrder(
    domainOrderQuery.data?.order ?? [],
    domains.map((d) => d.code)
  );
  const orderedDomains = effectiveDomainOrder
    .map((code) => domains.find((d) => d.code === code))
    .filter((d): d is (typeof domains)[number] => Boolean(d));

  const tabs = orderedDomains.map((domain) => {
    const domainKpis = kpis.filter((k) => k.domain === domain.id);
    return {
      value: domain.code,
      label: `${domain.name} (${domainKpis.length})`,
      content: (
        <KpiTable
          kpis={domainKpis}
          projectId={projectId}
          domainId={domain.id}
          onSelect={setSelectedKpiId}
          onArchive={handleArchive}
        />
      ),
    };
  });

  return (
    <div className="flex-1 space-y-4 overflow-y-auto p-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold text-foreground">Business Rules &amp; KPIs</h1>
          <p className="text-sm text-muted-foreground">
            {view === "archived"
              ? `${kpis.length} archived KPI${kpis.length === 1 ? "" : "s"}.`
              : kpis.length === 0
                ? "No KPIs yet."
                : `${validatedCount} of ${kpis.length} KPI${kpis.length === 1 ? "" : "s"} validated.`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex gap-1 rounded-lg bg-muted/40 p-1">
            <ViewButton label="Active" active={view === "active"} onClick={() => setView("active")} />
            <ViewButton label="Archived" active={view === "archived"} onClick={() => setView("archived")} />
          </div>
          {view === "active" && (
            <>
              <Link href={`/orgs/${orgSlug}/projects/${projectId}/kpis/documents`}>
                <Button variant="secondary">Documents</Button>
              </Link>
              <Button onClick={() => setNewKpiOpen(true)}>New KPI</Button>
            </>
          )}
        </div>
      </div>

      {actionError && <p className="text-sm text-error">{actionError}</p>}

      {view === "archived" ? (
        <ArchivedKpiTable kpis={kpis} onUnarchive={handleUnarchive} unarchivePending={unarchiveKpi.isPending} />
      ) : kpis.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Upload a business document and extract KPIs with AI, or create one manually.
        </p>
      ) : (
        <div className="space-y-1">
          <SortableTabs
            tabs={tabs}
            order={effectiveDomainOrder}
            onReorder={(newOrder) => saveDomainOrder.mutate(newOrder)}
          />
          {saveDomainOrder.isPending && <p className="text-xs text-muted-foreground">Saving order…</p>}
          {saveDomainOrder.isError && <p className="text-xs text-error">Failed to save order.</p>}
        </div>
      )}

      <NewKpiDialog
        open={newKpiOpen}
        onOpenChange={setNewKpiOpen}
        projectId={projectId}
        domains={domains}
      />

      {selectedKpiId && (
        <KpiDetailDrawer
          kpiId={selectedKpiId}
          projectId={projectId}
          open={selectedKpiId !== null}
          onOpenChange={(open) => !open && setSelectedKpiId(null)}
        />
      )}
    </div>
  );
}

function ViewButton({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={
        "rounded-md px-3 py-1 text-xs font-medium transition-colors " +
        (active ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground")
      }
    >
      {label}
    </button>
  );
}

function KpiTable({
  kpis,
  projectId,
  domainId,
  onSelect,
  onArchive,
}: {
  kpis: ProjectKpiSummary[];
  projectId: number;
  domainId: number;
  onSelect: (id: number) => void;
  onArchive: (id: number) => void;
}) {
  const scope = `kpi_lines:${domainId}`;
  const lineOrderQuery = useUiOrder(projectId, scope);
  const saveLineOrder = useSaveUiOrder(projectId, scope);
  const { sort, toggleSort } = useTableSort<KpiSortKey>();

  if (kpis.length === 0) return <p className="text-sm text-muted-foreground">No KPIs in this domain yet.</p>;

  const effectiveOrder = mergeOrder(
    lineOrderQuery.data?.order ?? [],
    kpis.map((k) => String(k.id))
  );
  // Row order here is a saved per-(user, project) preference (KPI_PROCESSING.md
  // §14). A column sort overrides it as a view only — nothing is persisted, and
  // clearing the sort restores the saved order — so drag is suspended while one
  // is active rather than letting a drop write back the sort's order.
  const orderedKpis = sortRows(
    effectiveOrder
      .map((id) => kpis.find((k) => String(k.id) === id))
      .filter((k): k is ProjectKpiSummary => Boolean(k)),
    sort,
    KPI_SORT_ACCESSORS
  );

  return (
    <div className="space-y-1">
      <SortableRows items={effectiveOrder} onReorder={(newOrder) => saveLineOrder.mutate(newOrder)}>
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="w-8 px-2 py-2" />
                <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Name
                </SortableTh>
                <SortableTh sortKey="formula" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Formula
                </SortableTh>
                <SortableTh sortKey="granularity" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Granularity
                </SortableTh>
                <SortableTh sortKey="status" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Status
                </SortableTh>
                <SortableTh sortKey="lineage_count" sort={sort} onToggle={toggleSort} className="px-3 py-2">
                  Lineage
                </SortableTh>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {orderedKpis.map((kpi) => (
                <SortableRow
                  key={kpi.id}
                  id={String(kpi.id)}
                  disabled={sort !== null}
                  className="cursor-pointer border-t border-border hover:bg-muted/30"
                  onClick={() => onSelect(kpi.id)}
                >
                  <td className="px-3 py-2 font-medium text-foreground">
                    {kpi.name}
                    {kpi.duplicate_of && (
                      <span className="ml-2 align-middle">
                        <StatusPill tone="warning">possible duplicate</StatusPill>
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 font-mono text-xs text-muted-foreground">{kpi.formula ?? "—"}</td>
                  <td className="px-3 py-2 text-muted-foreground">{kpi.granularity ?? "—"}</td>
                  <td className="px-3 py-2">
                    <StatusPill tone={STATUS_TONE[kpi.status]}>{kpi.status}</StatusPill>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {kpi.lineage_count > 0 ? `✓ ${kpi.lineage_count} linked` : "⚠ not linked"}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      aria-label={`Archive ${kpi.name}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onArchive(kpi.id);
                      }}
                      className="text-error hover:underline"
                    >
                      Archive
                    </button>
                  </td>
                </SortableRow>
              ))}
            </tbody>
          </table>
        </div>
      </SortableRows>
      {saveLineOrder.isPending && <p className="text-xs text-muted-foreground">Saving order…</p>}
      {saveLineOrder.isError && <p className="text-xs text-error">Failed to save order.</p>}
    </div>
  );
}

function ArchivedKpiTable({
  kpis,
  onUnarchive,
  unarchivePending,
}: {
  kpis: ProjectKpiSummary[];
  onUnarchive: (id: number) => void;
  unarchivePending: boolean;
}) {
  const { sort, toggleSort } = useTableSort<ArchivedSortKey>();

  if (kpis.length === 0) {
    return <p className="text-sm text-muted-foreground">No archived KPIs.</p>;
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-sm">
        <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
          <tr>
            <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-3 py-2">
              Name
            </SortableTh>
            <SortableTh sortKey="domain" sort={sort} onToggle={toggleSort} className="px-3 py-2">
              Domain
            </SortableTh>
            <SortableTh sortKey="status" sort={sort} onToggle={toggleSort} className="px-3 py-2">
              Status
            </SortableTh>
            <SortableTh sortKey="archived_at" sort={sort} onToggle={toggleSort} className="px-3 py-2">
              Archived
            </SortableTh>
            <th className="px-3 py-2" />
          </tr>
        </thead>
        <tbody>
          {sortRows(kpis, sort, {
            name: (k) => k.name,
            domain: (k) => k.domain_name,
            status: (k) => k.status,
            // The cell renders a locale string, which sorts wrong as text —
            // compare the raw ISO timestamp instead.
            archived_at: (k) => k.archived_at,
          }).map((kpi) => (
            <tr key={kpi.id} className="border-t border-border">
              <td className="px-3 py-2 font-medium text-foreground">{kpi.name}</td>
              <td className="px-3 py-2 text-muted-foreground">{kpi.domain_name}</td>
              <td className="px-3 py-2">
                <StatusPill tone={STATUS_TONE[kpi.status]}>{kpi.status}</StatusPill>
              </td>
              <td className="px-3 py-2 text-muted-foreground">
                {kpi.archived_at ? new Date(kpi.archived_at).toLocaleString() : "—"}
              </td>
              <td className="px-3 py-2 text-right">
                <Button
                  variant="secondary"
                  className="px-2 py-1 text-xs"
                  onClick={() => onUnarchive(kpi.id)}
                  disabled={unarchivePending}
                >
                  Unarchive
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NewKpiDialog({
  open,
  onOpenChange,
  projectId,
  domains,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: number;
  domains: { id: number; name: string }[];
}) {
  const createKpi = useCreateKpi(projectId);
  const [form, setForm] = useState({ name: "", domain: domains[0]?.id ?? 0, description: "", formula: "", granularity: "" });
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async () => {
    setError(null);
    try {
      await createKpi.mutateAsync(form);
      setForm({ name: "", domain: domains[0]?.id ?? 0, description: "", formula: "", granularity: "" });
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to create KPI.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New KPI">
      <div className="space-y-3">
        {error && <p className="text-sm text-error">{error}</p>}
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Name</label>
          <Input value={form.name} onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))} />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Domain</label>
          <Select
            value={form.domain}
            onChange={(e) => setForm((p) => ({ ...p, domain: Number(e.target.value) }))}
          >
            {domains.map((d) => (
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
            onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Formula</label>
          <Input value={form.formula} onChange={(e) => setForm((p) => ({ ...p, formula: e.target.value }))} />
        </div>
        <div className="space-y-1">
          <label className="text-sm font-medium text-foreground">Granularity</label>
          <Input
            placeholder="e.g. Monthly"
            value={form.granularity}
            onChange={(e) => setForm((p) => ({ ...p, granularity: e.target.value }))}
          />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!form.name.trim() || createKpi.isPending}>
            {createKpi.isPending ? "Creating…" : "Create"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
