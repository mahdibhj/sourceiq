"use client";

import { useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import {
  useApiEndpoints,
  useBulkCreateApiEndpoints,
  useDeleteApiEndpoint,
  useDiscoverApiEndpoints,
} from "@/hooks/useApiEndpoints";
import type { ApiEndpoint, DataSource, EndpointProposal } from "@/types/datasource";
import { EndpointForm } from "./endpoint-form";

/** An API datasource's endpoints — the API counterpart of "the tables a
 * database exposes" (API_DATASOURCES.md). Discovery proposes,
 * the user keeps what they want; nothing is created without a tick. */
export function EndpointsPanel({
  open,
  onOpenChange,
  datasource,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  datasource: DataSource;
}) {
  const isOdata = datasource.db_type.code === "odata";
  const { data: endpoints, isLoading, error } = useApiEndpoints(datasource.id, { enabled: open });
  const [editing, setEditing] = useState<ApiEndpoint | "new" | null>(null);

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title={`${datasource.name} — endpoints`}>
      <div className="space-y-4">
        <p className="text-xs text-muted-foreground">
          Each endpoint becomes a table in the catalog (plus one per nested list of records), once introspected from
          Schema Explorer.
        </p>

        <Discovery datasourceId={datasource.id} isOdata={isOdata} />

        {editing !== null ? (
          <EndpointForm
            key={editing === "new" ? "new" : editing.id}
            datasourceId={datasource.id}
            endpoint={editing === "new" ? null : editing}
            isOdata={isOdata}
            onDone={() => setEditing(null)}
          />
        ) : (
          <Button type="button" variant="secondary" onClick={() => setEditing("new")}>
            Add endpoint
          </Button>
        )}

        {isLoading && <p className="text-sm text-muted-foreground">Loading endpoints…</p>}
        {error && <p className="text-sm text-error">{error.message}</p>}
        {endpoints && endpoints.length === 0 && (
          <p className="text-sm text-muted-foreground">No endpoints yet — discover them or add one by hand.</p>
        )}
        {endpoints && endpoints.length > 0 && (
          <EndpointsTable datasourceId={datasource.id} endpoints={endpoints} onEdit={setEditing} />
        )}
      </div>
    </Drawer>
  );
}

function EndpointsTable({
  datasourceId,
  endpoints,
  onEdit,
}: {
  datasourceId: number;
  endpoints: ApiEndpoint[];
  onEdit: (endpoint: ApiEndpoint) => void;
}) {
  const remove = useDeleteApiEndpoint(datasourceId);
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-xs">
        <thead className="bg-muted text-left text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">Endpoint</th>
            <th className="px-3 py-2 font-medium">Pagination</th>
            <th className="px-3 py-2 font-medium">Tables</th>
            <th className="px-3 py-2 font-medium text-right">Actions</th>
          </tr>
        </thead>
        <tbody>
          {endpoints.map((endpoint) => (
            <tr key={endpoint.id} className="border-t border-border">
              <td className="px-3 py-2">
                <div className="font-medium text-foreground">
                  {endpoint.group}.{endpoint.name}
                  {!endpoint.is_active && <span className="ml-1 font-normal text-muted-foreground">(inactive)</span>}
                </div>
                <div className="font-mono text-muted-foreground">{endpoint.path}</div>
              </td>
              <td className="px-3 py-2 text-muted-foreground">{endpoint.pagination.type}</td>
              <td
                className="px-3 py-2 text-muted-foreground"
                title={endpoint.tables.map((t) => t.table_name).join(", ")}
              >
                {endpoint.tables.length || "—"}
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-right">
                <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => onEdit(endpoint)}>
                  Edit
                </Button>
                <Button
                  variant="ghost"
                  className="px-2 py-1 text-xs"
                  title="Its tables stay in the catalog; remove them from the introspection picker."
                  onClick={() => remove.mutate(endpoint.id)}
                >
                  Delete
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Discovery({ datasourceId, isOdata }: { datasourceId: number; isOdata: boolean }) {
  const discover = useDiscoverApiEndpoints(datasourceId);
  const create = useBulkCreateApiEndpoints(datasourceId);
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const fileRef = useRef<HTMLInputElement>(null);

  const proposals = useMemo(() => discover.data?.proposals ?? [], [discover.data]);
  const visible = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return needle
      ? proposals.filter((p) => `${p.name} ${p.path} ${p.summary}`.toLowerCase().includes(needle))
      : proposals;
  }, [proposals, filter]);

  const run = (source: { url?: string } | FormData) => {
    setSelected(new Set());
    create.reset();
    discover.mutate(source);
  };

  const runFromFile = () => {
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    const body = new FormData();
    body.append("document", file);
    run(body);
  };

  const toggle = (path: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const createSelected = () => {
    const chosen: EndpointProposal[] = proposals.filter((p) => selected.has(p.path));
    create.mutate(chosen, { onSuccess: () => setSelected(new Set()) });
  };

  if (!open) {
    return (
      <Button type="button" onClick={() => (isOdata ? (setOpen(true), run({})) : setOpen(true))}>
        {isOdata ? "Discover from $metadata" : "Import from OpenAPI"}
      </Button>
    );
  }

  return (
    <div className="space-y-3 rounded-lg border border-border p-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-foreground">
          {isOdata ? "Entity sets in $metadata" : "Import from an OpenAPI 3 document"}
        </h3>
        <Button type="button" variant="ghost" className="px-2 py-1 text-xs" onClick={() => setOpen(false)}>
          Close
        </Button>
      </div>

      {!isOdata && (
        <div className="space-y-2">
          <div className="flex gap-2">
            <Input
              aria-label="OpenAPI document URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="/openapi.json or https://…/openapi.yaml"
            />
            <Button
              type="button"
              variant="secondary"
              disabled={!url.trim() || discover.isPending}
              onClick={() => run({ url })}
            >
              Read
            </Button>
          </div>
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span>or upload it:</span>
            <input
              ref={fileRef}
              type="file"
              accept=".json,.yaml,.yml"
              aria-label="OpenAPI document file"
              onChange={runFromFile}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            A document on the API itself is read with this datasource&apos;s authentication; one elsewhere is read
            without it.
          </p>
        </div>
      )}

      {discover.isPending && <p className="text-xs text-muted-foreground">Reading…</p>}
      {discover.error && <p className="text-xs text-error">{discover.error.message}</p>}
      {discover.data?.warnings.map((warning) => (
        <p key={warning} className="text-xs text-warning">
          {warning}
        </p>
      ))}

      {proposals.length > 0 && (
        <>
          <Input
            aria-label="Filter proposals"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={`Filter ${proposals.length} proposals…`}
          />
          <ul className="modern-scrollbar max-h-72 space-y-1 overflow-auto">
            {visible.map((proposal) => (
              <li key={proposal.path}>
                <label className="flex cursor-pointer items-start gap-2 rounded px-1 py-1 text-xs hover:bg-muted/40">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    disabled={proposal.already_exists}
                    checked={selected.has(proposal.path)}
                    onChange={() => toggle(proposal.path)}
                  />
                  <span className="min-w-0">
                    <span className="font-medium text-foreground">{proposal.name}</span>{" "}
                    <span className="font-mono text-muted-foreground">{proposal.path}</span>
                    {proposal.already_exists && <span className="text-muted-foreground"> — already added</span>}
                    {(proposal.summary || proposal.note) && (
                      <span className="block text-muted-foreground">
                        {[proposal.summary, proposal.note].filter(Boolean).join(" · ")}
                      </span>
                    )}
                  </span>
                </label>
              </li>
            ))}
          </ul>
          {create.error && <p className="text-xs text-error">{create.error.message}</p>}
          {create.isSuccess && (
            <p className="text-xs text-success">
              {create.data.length} endpoint{create.data.length === 1 ? "" : "s"} added.
            </p>
          )}
          <Button type="button" disabled={selected.size === 0 || create.isPending} onClick={createSelected}>
            {create.isPending ? "Adding…" : `Add ${selected.size} selected`}
          </Button>
        </>
      )}
    </div>
  );
}
