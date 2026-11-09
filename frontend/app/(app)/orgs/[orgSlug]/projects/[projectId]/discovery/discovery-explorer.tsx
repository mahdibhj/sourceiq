"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useDatasources, useSchemaPreview, useTables, useTriggerIntrospect } from "@/hooks/useCatalog";
import { type DiscoveryDiff, diffSourceAndCatalog, introspectionRequest, objectKey } from "@/lib/discovery/diff";
import { cn } from "@/lib/utils/cn";
import type { TableRef } from "@/types/catalog";

/** Introspection runs in the background: the catalog is re-read this often,
 * for this long, after queuing it. */
const POLL_MS = 3000;
const POLL_WINDOW_MS = 60_000;

/**
 * Discovery: what a source exposes against what is catalogued — new objects
 * to pick, catalogued objects the source no longer exposes, and what is
 * already in the catalog. Reads the live object listing (`schema-preview`,
 * names only, no data) one data source at a time; the selection is catalogued
 * through the existing introspection (`catalog: run`).
 */
export function DiscoveryExplorer({
  orgSlug,
  projectId,
  canRun,
  canViewDatasources,
}: {
  orgSlug: string;
  projectId: number;
  canRun: boolean;
  canViewDatasources: boolean;
}) {
  const base = `/orgs/${orgSlug}/projects/${projectId}`;
  const { data: datasources, isLoading: datasourcesLoading } = useDatasources(projectId);
  const [chosenId, setChosenId] = useState<number | null>(null);
  const datasourceId = chosenId ?? datasources?.[0]?.id ?? null;
  const datasource = datasources?.find((d) => d.id === datasourceId) ?? null;

  return (
    <div className="flex-1 space-y-5 overflow-y-auto p-4">
      <div>
        <h1 className="text-lg font-semibold text-foreground">Discovery</h1>
        <p className="text-sm text-muted-foreground">
          What each source exposes against what is already catalogued. Only object names are read from the source — no
          data — and nothing enters the catalog until you introspect it.
        </p>
      </div>

      {datasourcesLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : !datasources || datasources.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No data source yet.{" "}
          {canViewDatasources && (
            <>
              Connect one in{" "}
              <Link href={`${base}/datasources`} className="text-primary hover:underline">
                Data Sources
              </Link>{" "}
              first.
            </>
          )}
        </p>
      ) : (
        <>
          <div role="group" aria-label="Data source" className="flex flex-wrap items-center gap-1.5">
            {datasources.map((d) => (
              <button
                key={d.id}
                type="button"
                aria-pressed={d.id === datasourceId}
                onClick={() => setChosenId(d.id)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                  d.id === datasourceId
                    ? "border-primary bg-primary/10 text-primary"
                    : "border-border text-muted-foreground hover:text-foreground"
                )}
              >
                {d.name}
              </button>
            ))}
          </div>
          {datasource && (
            <DatasourceDiscovery
              // A fresh selection and notice per data source.
              key={datasource.id}
              datasourceId={datasource.id}
              datasourceName={datasource.name}
              isApi={datasource.db_type?.kind === "api"}
              base={base}
              canRun={canRun}
              canViewDatasources={canViewDatasources}
            />
          )}
        </>
      )}
    </div>
  );
}

function DatasourceDiscovery({
  datasourceId,
  datasourceName,
  isApi,
  base,
  canRun,
  canViewDatasources,
}: {
  datasourceId: number;
  datasourceName: string;
  isApi: boolean;
  base: string;
  canRun: boolean;
  canViewDatasources: boolean;
}) {
  const [polling, setPolling] = useState(false);
  const preview = useSchemaPreview(datasourceId);
  const tables = useTables(datasourceId, { refetchInterval: polling ? POLL_MS : false });
  const introspect = useTriggerIntrospect(datasourceId);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!polling) return;
    const timer = setTimeout(() => setPolling(false), POLL_WINDOW_MS);
    return () => clearTimeout(timer);
  }, [polling]);

  const diff = useMemo<DiscoveryDiff | null>(
    () => (preview.data && tables.data ? diffSourceAndCatalog(preview.data, tables.data) : null),
    [preview.data, tables.data]
  );

  // Drop from the selection whatever has since been catalogued.
  const selectedRefs: TableRef[] = (diff?.newObjects ?? []).filter((ref) =>
    selected.has(objectKey(ref.schema_name, ref.table_name))
  );

  const toggle = (ref: TableRef) => {
    setConfirming(false);
    const key = objectKey(ref.schema_name, ref.table_name);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const allSelected = !!diff && diff.newObjects.length > 0 && selectedRefs.length === diff.newObjects.length;
  const toggleAll = () => {
    setConfirming(false);
    setSelected(allSelected || !diff ? new Set() : new Set(diff.newObjects.map((r) => objectKey(r.schema_name, r.table_name))));
  };

  const submit = async () => {
    if (!diff || selectedRefs.length === 0) return;
    if (diff.missing.length > 0 && !confirming) {
      setConfirming(true);
      return;
    }
    setActionError(null);
    try {
      const result = await introspect.mutateAsync(introspectionRequest(diff, selectedRefs));
      setSelected(new Set());
      setConfirming(false);
      setNotice(
        `Introspection queued for ${selectedRefs.length} new object${selectedRefs.length === 1 ? "" : "s"}` +
          (result.deleted_count > 0
            ? `; ${result.deleted_count} table${result.deleted_count === 1 ? "" : "s"} no longer in the source removed from the catalog.`
            : ".")
      );
      setPolling(true);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to trigger introspection.");
    }
  };

  if (preview.isLoading || tables.isLoading) {
    return <p className="text-sm text-muted-foreground">Reading {datasourceName}…</p>;
  }
  if (preview.error) {
    return (
      <div className="space-y-2">
        <p role="alert" className="text-sm text-error">
          Could not read the objects {datasourceName} exposes:{" "}
          {preview.error instanceof Error ? preview.error.message : "unknown error"}
        </p>
        <Button variant="secondary" onClick={() => preview.refetch()}>
          Try again
        </Button>
      </div>
    );
  }
  if (tables.error || !diff) {
    return (
      <p className="text-sm text-error">{tables.error instanceof Error ? tables.error.message : "Failed to load the catalog."}</p>
    );
  }

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Tile label="New in source" value={diff.newObjects.length} highlight={diff.newObjects.length > 0} />
        <Tile label="Catalogued" value={diff.catalogued.length + diff.derived.length} />
        <Tile label="Missing from source" value={diff.missing.length} warn={diff.missing.length > 0} />
        <div className="flex items-center justify-end">
          <Button variant="secondary" onClick={() => preview.refetch()} disabled={preview.isFetching}>
            {preview.isFetching ? "Reading…" : "Re-read source"}
          </Button>
        </div>
      </div>

      {isApi && (
        <p className="text-xs text-muted-foreground">
          An API source exposes the endpoints configured on it.
          {canViewDatasources && (
            <>
              {" "}
              New endpoints are proposed from its OpenAPI document or OData metadata in{" "}
              <Link href={`${base}/datasources`} className="text-primary hover:underline">
                Data Sources
              </Link>
              .
            </>
          )}
        </p>
      )}

      {notice && (
        <p role="status" className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-primary">
          {notice} The catalog updates here as it completes.
        </p>
      )}
      {actionError && (
        <p role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
          {actionError}
        </p>
      )}

      <section aria-labelledby="discovery-new" className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 id="discovery-new" className="text-sm font-semibold text-foreground">
              New in source <span className="font-normal text-muted-foreground">({diff.newObjects.length})</span>
            </h2>
            <p className="text-xs text-muted-foreground">Exposed by the source, not catalogued yet.</p>
          </div>
          {canRun && diff.newObjects.length > 0 && (
            <div className="flex items-center gap-2">
              <Button variant="ghost" onClick={toggleAll}>
                {allSelected ? "Clear selection" : "Select all"}
              </Button>
              <Button onClick={submit} disabled={selectedRefs.length === 0 || introspect.isPending}>
                {introspect.isPending ? "Queuing…" : `Introspect selected (${selectedRefs.length})`}
              </Button>
            </div>
          )}
        </div>

        {confirming && (
          <div role="alert" className="space-y-2 rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
            <p>
              Introspection keeps the catalog in step with the source: the {diff.missing.length} catalogued table
              {diff.missing.length === 1 ? "" : "s"} the source no longer exposes will be removed from the catalog, with
              their columns, relations and documentation. This can&apos;t be undone.
            </p>
            <div className="flex gap-2">
              <Button variant="destructive" onClick={submit} disabled={introspect.isPending}>
                Remove and introspect
              </Button>
              <Button variant="secondary" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
            </div>
          </div>
        )}

        {diff.newObjects.length === 0 ? (
          <p className="text-xs text-muted-foreground">Everything this source exposes is already catalogued.</p>
        ) : (
          <ul className="grid max-h-80 grid-cols-1 gap-1 overflow-y-auto rounded-lg border border-border p-2 sm:grid-cols-2 lg:grid-cols-3">
            {diff.newObjects.map((ref) => {
              const name = `${ref.schema_name}.${ref.table_name}`;
              return (
                <li key={name} className="flex items-center gap-2 text-sm">
                  {canRun ? (
                    <label className="flex cursor-pointer items-center gap-2">
                      <Checkbox
                        checked={selected.has(objectKey(ref.schema_name, ref.table_name))}
                        onChange={() => toggle(ref)}
                        aria-label={`Select ${name}`}
                      />
                      <span className="truncate">{name}</span>
                    </label>
                  ) : (
                    <span className="truncate">{name}</span>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section aria-labelledby="discovery-missing" className="space-y-2">
        <div>
          <h2 id="discovery-missing" className="text-sm font-semibold text-foreground">
            Missing from source <span className="font-normal text-muted-foreground">({diff.missing.length})</span>
          </h2>
          <p className="text-xs text-muted-foreground">
            Catalogued, but the source no longer exposes them — renamed, dropped, or out of this connection&apos;s
            reach. Their catalog entries are kept until the next introspection.
          </p>
        </div>
        {diff.missing.length === 0 ? (
          <p className="text-xs text-muted-foreground">Nothing missing.</p>
        ) : (
          <TableLinks tables={diff.missing} base={base} warn />
        )}
      </section>

      <section aria-labelledby="discovery-catalogued" className="space-y-2">
        <div>
          <h2 id="discovery-catalogued" className="text-sm font-semibold text-foreground">
            Already catalogued{" "}
            <span className="font-normal text-muted-foreground">({diff.catalogued.length + diff.derived.length})</span>
          </h2>
          {diff.derived.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Includes {diff.derived.length} table{diff.derived.length === 1 ? "" : "s"} split out of API records.
            </p>
          )}
        </div>
        {diff.catalogued.length + diff.derived.length === 0 ? (
          <p className="text-xs text-muted-foreground">Nothing catalogued yet.</p>
        ) : (
          <TableLinks tables={[...diff.catalogued, ...diff.derived]} base={base} />
        )}
      </section>
    </div>
  );
}

function TableLinks({
  tables,
  base,
  warn,
}: {
  tables: { id: number; schema_name: string; table_name: string; row_count: number | null }[];
  base: string;
  warn?: boolean;
}) {
  return (
    <ul className="grid max-h-80 grid-cols-1 gap-1 overflow-y-auto rounded-lg border border-border p-2 sm:grid-cols-2 lg:grid-cols-3">
      {tables.map((table) => (
        <li key={table.id} className="truncate text-sm">
          <Link
            href={`${base}/catalog?openTable=${table.id}`}
            className={cn("hover:underline", warn ? "text-warning" : "text-foreground")}
          >
            {table.schema_name}.{table.table_name}
          </Link>
          {table.row_count !== null && (
            <span className="ml-1.5 text-xs text-muted-foreground">{table.row_count.toLocaleString()} rows</span>
          )}
        </li>
      ))}
    </ul>
  );
}

function Tile({ label, value, warn, highlight }: { label: string; value: number; warn?: boolean; highlight?: boolean }) {
  return (
    <div className="rounded-lg border border-border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("text-lg font-semibold", warn ? "text-warning" : highlight ? "text-primary" : "text-foreground")}>
        {value}
      </p>
    </div>
  );
}
