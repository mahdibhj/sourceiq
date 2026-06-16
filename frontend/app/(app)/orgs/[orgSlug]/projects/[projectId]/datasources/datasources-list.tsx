"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { deleteDataSource, testDataSourceConnection } from "@/lib/actions/datasources";
import { DB_TYPE_LOGOS } from "@/lib/logos";
import type { ConnectionStatus, DataSource, DBType, LlmDataExposure } from "@/types/datasource";
import { DataSourceDrawer } from "./datasource-drawer";
import { EndpointsPanel } from "./endpoints-panel";

const STATUS_TONE: Record<ConnectionStatus, "success" | "error" | "neutral"> = {
  ok: "success",
  failed: "error",
  untested: "neutral",
};

// Shown only when it isn't "full": a badge on every row would be noise, while
// a badge on the two restricted levels is the answer to "which of our
// connections are locked down?" at a glance. Set in the datasource drawer.
const EXPOSURE_BADGE: Record<Exclude<LlmDataExposure, "full">, string> = {
  no_sample_rows: "No sample rows",
  metadata_only: "Structure only",
};

type SortKey = "name" | "db_type" | "host" | "connection_status";

/** What the Host column shows: host:port for a database, the base URL's
 * host for an API (API_DATASOURCES.md). */
function connectionLocation(d: DataSource): string {
  if (d.api_connection) {
    try {
      return new URL(d.api_connection.base_url).host;
    } catch {
      return d.api_connection.base_url;
    }
  }
  return `${d.host}:${d.port}`;
}

const SORT_ACCESSORS = {
  name: (d: DataSource) => d.name,
  db_type: (d: DataSource) => d.db_type.name,
  // Port is numeric, so pad it — otherwise ":5432" and ":900" sort by first
  // digit within the same host.
  host: (d: DataSource) => (d.api_connection ? connectionLocation(d) : `${d.host}:${String(d.port).padStart(6, "0")}`),
  connection_status: (d: DataSource) => d.connection_status,
};

export function DataSourcesList({
  orgSlug,
  projectId,
  datasources,
  dbTypes,
  canManage,
  canManageConnection = false,
}: {
  orgSlug: string;
  projectId: number;
  datasources: DataSource[];
  dbTypes: DBType[];
  canManage: boolean;
  canManageConnection?: boolean;
}) {
  const router = useRouter();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editing, setEditing] = useState<DataSource | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();

  const openCreate = () => {
    setEditing(null);
    setDrawerOpen(true);
  };

  const openEdit = (datasource: DataSource) => {
    setEditing(datasource);
    setDrawerOpen(true);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <h2 className="text-lg font-semibold text-foreground">Data Sources</h2>
        {canManageConnection && <Button onClick={openCreate}>New datasource</Button>}
      </div>

      {datasources.length === 0 ? (
        <p className="text-sm text-muted-foreground">No datasources connected yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <SortableTh sortKey="name" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Name
                </SortableTh>
                <SortableTh sortKey="db_type" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Type
                </SortableTh>
                <SortableTh sortKey="host" sort={sort} onToggle={toggleSort} className="px-4 py-2 font-medium">
                  Host
                </SortableTh>
                <SortableTh
                  sortKey="connection_status"
                  sort={sort}
                  onToggle={toggleSort}
                  className="px-4 py-2 font-medium"
                >
                  Status
                </SortableTh>
                {canManage && <th className="px-4 py-2 font-medium text-right">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {sortRows(datasources, sort, SORT_ACCESSORS).map((datasource) => (
                <DataSourceRow
                  key={datasource.id}
                  orgSlug={orgSlug}
                  projectId={projectId}
                  datasource={datasource}
                  canManage={canManage}
                  onEdit={() => openEdit(datasource)}
                  onChanged={() => router.refresh()}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <DataSourceDrawer
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        orgSlug={orgSlug}
        projectId={projectId}
        dbTypes={dbTypes}
        datasource={editing}
        onSaved={() => router.refresh()}
        canEditConnection={canManageConnection}
      />
    </div>
  );
}

function DataSourceRow({
  orgSlug,
  projectId,
  datasource,
  canManage,
  onEdit,
  onChanged,
}: {
  orgSlug: string;
  projectId: number;
  datasource: DataSource;
  canManage: boolean;
  onEdit: () => void;
  onChanged: () => void;
}) {
  const [testing, setTesting] = useState(false);
  const [testMessage, setTestMessage] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [endpointsOpen, setEndpointsOpen] = useState(false);

  const handleTest = async () => {
    setTesting(true);
    setTestMessage(null);
    const result = await testDataSourceConnection(orgSlug, projectId, datasource.id);
    setTesting(false);
    if (!result.ok) {
      setTestMessage(result.error);
      return;
    }
    setTestMessage(result.data.ok ? "Connected." : result.data.message || "Connection failed.");
    onChanged();
  };

  const handleDelete = async () => {
    setDeleting(true);
    const result = await deleteDataSource(orgSlug, projectId, datasource.id);
    setDeleting(false);
    setConfirmDelete(false);
    if (result.ok) onChanged();
  };

  return (
    <tr className="border-t border-border">
      <td className="px-4 py-2 font-medium text-foreground">{datasource.name}</td>
      <td className="px-4 py-2">
        <div className="flex items-center gap-2">
          {DB_TYPE_LOGOS[datasource.db_type.code] && (
            <Image
              src={DB_TYPE_LOGOS[datasource.db_type.code]}
              alt={datasource.db_type.name}
              width={18}
              height={18}
              className="h-[18px] w-[18px] object-contain"
            />
          )}
          <span className="text-muted-foreground">{datasource.db_type.name}</span>
        </div>
      </td>
      <td className="px-4 py-2 text-muted-foreground">{connectionLocation(datasource)}</td>
      <td className="px-4 py-2">
        <div className="flex flex-wrap items-center gap-1">
          <StatusPill tone={STATUS_TONE[datasource.connection_status]}>{datasource.connection_status}</StatusPill>
          {datasource.llm_data_exposure !== "full" && (
            <span title="How much of this database's data may reach the AI provider">
              <StatusPill tone="info">{EXPOSURE_BADGE[datasource.llm_data_exposure]}</StatusPill>
            </span>
          )}
        </div>
        {testMessage && <p className="mt-1 text-xs text-muted-foreground">{testMessage}</p>}
      </td>
      {canManage && (
        <td className="px-4 py-2 text-right">
          <Button variant="ghost" onClick={handleTest} disabled={testing}>
            {testing ? "Testing…" : "Test"}
          </Button>
          {datasource.api_connection && (
            <Button variant="ghost" onClick={() => setEndpointsOpen(true)}>
              Endpoints
            </Button>
          )}
          <Button variant="ghost" onClick={onEdit}>
            Edit
          </Button>
          <Button variant="ghost" onClick={() => setConfirmDelete(true)}>
            Delete
          </Button>
          <Dialog open={confirmDelete} onOpenChange={setConfirmDelete} title="Delete datasource?">
            <p className="text-sm text-muted-foreground">This removes the connection to {datasource.name}.</p>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setConfirmDelete(false)}>
                Cancel
              </Button>
              <Button variant="destructive" onClick={handleDelete} disabled={deleting}>
                Delete
              </Button>
            </div>
          </Dialog>
          {datasource.api_connection && (
            <EndpointsPanel open={endpointsOpen} onOpenChange={setEndpointsOpen} datasource={datasource} />
          )}
        </td>
      )}
    </tr>
  );
}
