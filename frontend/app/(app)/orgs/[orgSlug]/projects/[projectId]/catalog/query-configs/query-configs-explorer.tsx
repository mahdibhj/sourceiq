"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { useCreateQueryConfig, useDatasources, useQueryConfigs } from "@/hooks/useCatalog";

type SortKey = "name" | "purpose" | "is_active";

export function QueryConfigsExplorer({ projectId }: { projectId: number }) {
  const { data: datasources } = useDatasources(projectId);
  const [datasourceId, setDatasourceId] = useState<number | null>(null);
  const activeDatasourceId = datasourceId ?? datasources?.[0]?.id ?? null;
  const { data: configs, isLoading, error } = useQueryConfigs(activeDatasourceId);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const { sort, toggleSort } = useTableSort<SortKey>();

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-foreground">SQL query configs</h1>
        {activeDatasourceId && <Button onClick={() => setDrawerOpen(true)}>New query config</Button>}
      </div>

      {datasources && datasources.length > 1 && (
        <Select
          value={activeDatasourceId ?? ""}
          onChange={(e) => setDatasourceId(Number(e.target.value))}
          className="max-w-xs"
        >
          {datasources.map((ds) => (
            <option key={ds.id} value={ds.id}>
              {ds.name}
            </option>
          ))}
        </Select>
      )}

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error ? (
        <p className="text-sm text-error">{error instanceof Error ? error.message : "Failed to load query configs."}</p>
      ) : !configs || configs.length === 0 ? (
        <p className="text-sm text-muted-foreground">No query configs yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Name
                </SortableTh>
                <SortableTh sortKey="purpose" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Purpose
                </SortableTh>
                <SortableTh sortKey="is_active" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Active
                </SortableTh>
              </tr>
            </thead>
            <tbody>
              {sortRows(configs, sort, {
                name: (c) => c.name,
                purpose: (c) => c.purpose,
                is_active: (c) => c.is_active,
              }).map((config) => (
                <tr key={config.id} className="border-t border-border">
                  <td className="px-4 py-2 font-medium text-foreground">{config.name}</td>
                  <td className="px-4 py-2">
                    <StatusPill tone="neutral">{config.purpose}</StatusPill>
                  </td>
                  <td className="px-4 py-2 text-muted-foreground">{config.is_active ? "Yes" : "No"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {activeDatasourceId && (
        <CreateQueryConfigDialog open={drawerOpen} onOpenChange={setDrawerOpen} datasourceId={activeDatasourceId} />
      )}
    </div>
  );
}

function CreateQueryConfigDialog({
  open,
  onOpenChange,
  datasourceId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  datasourceId: number;
}) {
  const createConfig = useCreateQueryConfig(datasourceId);
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("documentation");
  const [queryText, setQueryText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await createConfig.mutateAsync({ name, purpose, query_text: queryText });
      setName("");
      setQueryText("");
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New query config">
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}
        <div className="space-y-1">
          <label htmlFor="config-name" className="text-sm font-medium text-foreground">
            Name
          </label>
          <Input id="config-name" value={name} onChange={(e) => setName(e.target.value)} required />
        </div>
        <div className="space-y-1">
          <label htmlFor="config-purpose" className="text-sm font-medium text-foreground">
            Purpose
          </label>
          <Select id="config-purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)}>
            <option value="introspection">Introspection</option>
            <option value="profiling">Profiling</option>
            <option value="documentation">Documentation</option>
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="config-query" className="text-sm font-medium text-foreground">
            Query
          </label>
          <textarea
            id="config-query"
            rows={6}
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            required
          />
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={createConfig.isPending}>
            {createConfig.isPending ? "Creating…" : "Create"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
