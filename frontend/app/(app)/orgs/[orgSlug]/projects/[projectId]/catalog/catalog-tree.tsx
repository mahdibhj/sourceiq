"use client";

import Image from "next/image";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { StatusPill } from "@/components/ui/status-pill";
import { useDatasources, useTables, useTriggerIntrospect } from "@/hooks/useCatalog";
import { DB_TYPE_LOGOS } from "@/lib/logos";
import { useCatalogTabsStore } from "@/stores/catalog-tabs";
import type { DocumentationStatus, DsTableSummary, TableRef } from "@/types/catalog";
import { IntrospectPickerDialog } from "./introspect-picker-dialog";

const READINESS_TONE: Record<DocumentationStatus, "neutral" | "warning" | "success"> = {
  not_started: "neutral",
  draft: "warning",
  ready: "success",
};

export function CatalogTree({ projectId }: { projectId: number }) {
  const { data: datasources, isLoading } = useDatasources(projectId);

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (!datasources || datasources.length === 0) {
    return <p className="text-sm text-muted-foreground">No datasources connected yet.</p>;
  }

  return (
    <div className="space-y-3">
      {datasources.map((datasource) => (
        <DatasourceNode
          key={datasource.id}
          datasourceId={datasource.id}
          name={datasource.name}
          dbTypeCode={datasource.db_type.code}
        />
      ))}
    </div>
  );
}

// Introspection is async (Celery) — the trigger only confirms the task was queued,
// not that it finished. Poll for a bit afterward so the tree actually reflects the
// result instead of caching the pre-task empty state and never checking again.
const POLL_INTERVAL_MS = 2000;
const POLL_DURATION_MS = 20000;

function groupBySchema(tables: DsTableSummary[]): { schemaName: string; tables: DsTableSummary[] }[] {
  const map = new Map<string, DsTableSummary[]>();
  for (const table of tables) {
    const list = map.get(table.schema_name);
    if (list) list.push(table);
    else map.set(table.schema_name, [table]);
  }
  return Array.from(map.entries()).map(([schemaName, schemaTables]) => ({ schemaName, tables: schemaTables }));
}

function DatasourceNode({
  datasourceId,
  name,
  dbTypeCode,
}: {
  datasourceId: number;
  name: string;
  dbTypeCode: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [polling, setPolling] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const {
    data: tables,
    isLoading,
    error,
  } = useTables(datasourceId, { enabled: expanded, refetchInterval: polling ? POLL_INTERVAL_MS : false });
  const introspect = useTriggerIntrospect(datasourceId);
  const openDashboard = useCatalogTabsStore((s) => s.openDashboard);

  const schemaGroups = useMemo(() => (tables ? groupBySchema(tables) : []), [tables]);
  const query = search.trim().toLowerCase();
  const filteredGroups = useMemo(() => {
    if (!query) return schemaGroups;
    return schemaGroups
      .map((group) => ({
        ...group,
        tables: group.tables.filter((table) => table.table_name.toLowerCase().includes(query)),
      }))
      .filter((group) => group.tables.length > 0);
  }, [schemaGroups, query]);

  const handleIntrospect = async (tables: TableRef[]) => {
    setSubmitError(null);
    try {
      await introspect.mutateAsync(tables);
      setPickerOpen(false);
      setExpanded(true);
      setPolling(true);
      setTimeout(() => setPolling(false), POLL_DURATION_MS);
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : "Failed to trigger introspection.");
    }
  };

  return (
    <div>
      <div className="flex items-center justify-between gap-1">
        <div className="flex flex-1 items-center gap-1 overflow-hidden">
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            aria-label={expanded ? "Collapse schema list" : "Expand schema list"}
            className="shrink-0 px-1 py-1 text-xs text-muted-foreground hover:text-foreground"
          >
            {expanded ? "▾" : "▸"}
          </button>
          <button
            type="button"
            onClick={() => openDashboard(datasourceId, name)}
            className="flex flex-1 items-center gap-2 overflow-hidden rounded-md px-1 py-1 text-left text-sm font-medium text-foreground hover:bg-muted"
          >
            {DB_TYPE_LOGOS[dbTypeCode] && (
              <Image
                src={DB_TYPE_LOGOS[dbTypeCode]}
                alt={dbTypeCode}
                width={16}
                height={16}
                className="h-4 w-4 shrink-0 object-contain"
              />
            )}
            <span className="truncate">{name}</span>
          </button>
        </div>
        <Button
          variant="ghost"
          onClick={() => {
            setSubmitError(null);
            setPickerOpen(true);
          }}
          className="shrink-0 px-2 py-1 text-xs"
        >
          Introspect
        </Button>
      </div>
      <IntrospectPickerDialog
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        datasourceId={datasourceId}
        onIntrospect={handleIntrospect}
        isSubmitting={introspect.isPending}
        submitError={submitError}
      />
      {expanded && (
        <div className="ml-5 mt-1 space-y-0.5">
          {isLoading && <p className="text-xs text-muted-foreground">Loading schemas…</p>}
          {error && <p className="text-xs text-error">{(error as Error).message}</p>}
          {polling && <p className="text-xs text-muted-foreground">Waiting for introspection to finish…</p>}
          {!error && tables?.length === 0 && !polling && (
            <p className="text-xs text-muted-foreground">No tables yet — click Introspect above.</p>
          )}
          {!error && tables && tables.length > 0 && (
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search tables…"
              className="mb-1 w-full rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
            />
          )}
          {!error && tables && tables.length > 0 && query && filteredGroups.length === 0 && (
            <p className="text-xs text-muted-foreground">No tables match &quot;{search}&quot;.</p>
          )}
          {filteredGroups.map((group) => (
            <SchemaNode
              key={group.schemaName}
              schemaName={group.schemaName}
              tables={group.tables}
              defaultExpanded={schemaGroups.length === 1}
              forceExpanded={query.length > 0}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function SchemaNode({
  schemaName,
  tables,
  defaultExpanded,
  forceExpanded,
}: {
  schemaName: string;
  tables: DsTableSummary[];
  defaultExpanded: boolean;
  forceExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const openTable = useCatalogTabsStore((s) => s.openTable);
  const isExpanded = forceExpanded || expanded;

  return (
    <div>
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        aria-label={isExpanded ? "Collapse table list" : "Expand table list"}
        className="flex w-full items-center gap-1 rounded-md px-1 py-1 text-left text-sm text-foreground hover:bg-muted"
      >
        <span className="shrink-0 text-xs text-muted-foreground">{isExpanded ? "▾" : "▸"}</span>
        <span className="truncate font-medium">{schemaName}</span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">{tables.length}</span>
      </button>
      {isExpanded && (
        <div className="ml-5 mt-0.5 space-y-0.5">
          {tables.map((table) => (
            <button
              key={table.id}
              type="button"
              onClick={() => openTable(table.id)}
              className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left text-sm text-foreground hover:bg-muted"
            >
              <span className="flex min-w-0 items-center gap-1">
                {/* A child table of an API endpoint — a nested list of records
                    split into its own table (API_DATASOURCES.md). */}
                {table.api_source?.parent && (
                  <span className="shrink-0 text-xs text-muted-foreground" title={`Nested in ${table.api_source.parent}`}>
                    ↳
                  </span>
                )}
                <span className="truncate">{table.table_name}</span>
              </span>
              <StatusPill tone={READINESS_TONE[table.documentation_status]}>{table.documentation_status.replace("_", " ")}</StatusPill>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
