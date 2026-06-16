"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useSaveApiEndpoint, useTryApiEndpoint } from "@/hooks/useApiEndpoints";
import type { ApiEndpoint, ApiEndpointInput, Pagination, PaginationType, TryResult } from "@/types/datasource";

/** Add or edit one endpoint, with "Try" to see what its first records would
 * become before saving anything (API_DATASOURCES.md). */

const PAGINATION_TYPES: { value: PaginationType; label: string }[] = [
  { value: "none", label: "None — one request" },
  { value: "page", label: "Page number" },
  { value: "offset", label: "Offset / limit" },
  { value: "cursor", label: "Cursor" },
  { value: "link_header", label: "Link header (rel=next)" },
  { value: "next_url", label: "Next URL in the response" },
];

const PAGINATION_FIELDS: Record<PaginationType, { key: string; label: string; numeric?: boolean }[]> = {
  none: [],
  page: [
    { key: "page_param", label: "Page parameter" },
    { key: "size_param", label: "Page size parameter (optional)" },
    { key: "page_size", label: "Page size", numeric: true },
    { key: "first_page", label: "First page (0 or 1)", numeric: true },
  ],
  offset: [
    { key: "offset_param", label: "Offset parameter" },
    { key: "limit_param", label: "Limit parameter" },
    { key: "page_size", label: "Page size", numeric: true },
  ],
  cursor: [
    { key: "cursor_param", label: "Cursor parameter" },
    { key: "cursor_path", label: "Where the next cursor is in the response" },
  ],
  link_header: [],
  next_url: [{ key: "next_path", label: "Where the next URL is in the response" }],
  odata: [],
};

type FormState = {
  name: string;
  group: string;
  path: string;
  recordsPath: string;
  queryParams: string;
  paginationType: PaginationType;
  paginationParams: Record<string, string>;
  primaryKey: string;
  incrementalField: string;
  totalPath: string;
  isActive: boolean;
};

function initialState(endpoint: ApiEndpoint | null, isOdata: boolean): FormState {
  if (!endpoint) {
    return {
      name: "",
      group: isOdata ? "odata" : "api",
      path: "",
      recordsPath: "",
      queryParams: "",
      paginationType: isOdata ? "odata" : "none",
      paginationParams: {},
      primaryKey: "",
      incrementalField: "",
      totalPath: "",
      isActive: true,
    };
  }
  const { type, ...params } = endpoint.pagination ?? { type: "none" };
  return {
    name: endpoint.name,
    group: endpoint.group,
    path: endpoint.path,
    recordsPath: endpoint.records_path,
    queryParams: Object.entries(endpoint.query_params ?? {})
      .map(([key, value]) => `${key}=${value}`)
      .join("\n"),
    paginationType: (type as PaginationType) ?? "none",
    paginationParams: Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)])),
    primaryKey: (endpoint.primary_key ?? []).join(", "),
    incrementalField: endpoint.incremental_field,
    totalPath: endpoint.total_path,
    isActive: endpoint.is_active,
  };
}

function toInput(form: FormState, isOdata: boolean): Partial<ApiEndpointInput> {
  const pagination: Pagination = { type: isOdata ? "odata" : form.paginationType };
  for (const field of PAGINATION_FIELDS[pagination.type]) {
    const raw = (form.paginationParams[field.key] ?? "").trim();
    if (raw) pagination[field.key] = field.numeric ? Number(raw) : raw;
  }
  const queryParams: Record<string, string> = {};
  for (const line of form.queryParams.split("\n")) {
    const at = line.indexOf("=");
    if (at > 0) queryParams[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  const input: Partial<ApiEndpointInput> = {
    name: form.name.trim(),
    group: form.group.trim(),
    path: form.path.trim(),
    query_params: queryParams,
    pagination,
    incremental_field: form.incrementalField.trim(),
    is_active: form.isActive,
  };
  // OData declares its key, records and count — those fields aren't used there.
  if (!isOdata) {
    input.records_path = form.recordsPath.trim();
    input.total_path = form.totalPath.trim();
    input.primary_key = form.primaryKey
      .split(",")
      .map((k) => k.trim())
      .filter(Boolean);
  }
  return input;
}

export function EndpointForm({
  datasourceId,
  endpoint,
  isOdata,
  onDone,
}: {
  datasourceId: number;
  endpoint: ApiEndpoint | null;
  isOdata: boolean;
  onDone: () => void;
}) {
  const [form, setForm] = useState<FormState>(() => initialState(endpoint, isOdata));
  const [error, setError] = useState<string | null>(null);
  const save = useSaveApiEndpoint(datasourceId);
  const tryEndpoint = useTryApiEndpoint(datasourceId);
  const set = (patch: Partial<FormState>) => setForm((p) => ({ ...p, ...patch }));
  // Renaming changes the catalogued tables' names; the backend refuses it
  // once the endpoint has tables, so the form doesn't offer it.
  const namesLocked = (endpoint?.tables.length ?? 0) > 0;

  const handleSave = async () => {
    setError(null);
    try {
      await save.mutateAsync({ id: endpoint?.id ?? null, input: toInput(form, isOdata) });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save the endpoint.");
    }
  };

  const text = (id: string, label: string, key: keyof FormState, props: Record<string, unknown> = {}) => (
    <div className="space-y-1">
      <label htmlFor={id} className="text-xs font-medium text-foreground">
        {label}
      </label>
      <Input id={id} value={form[key] as string} onChange={(e) => set({ [key]: e.target.value })} {...props} />
    </div>
  );

  return (
    <div className="space-y-3 rounded-lg border border-border p-3">
      <h3 className="text-sm font-semibold text-foreground">{endpoint ? `Edit ${endpoint.name}` : "New endpoint"}</h3>
      {error && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
          {error}
        </div>
      )}

      <div className="grid grid-cols-2 gap-2">
        {text("ep-name", "Name (becomes the table name)", "name", { disabled: namesLocked })}
        {text("ep-group", "Group (becomes the schema)", "group", { disabled: namesLocked })}
      </div>
      {namesLocked && (
        <p className="text-xs text-muted-foreground">
          Its tables are in the catalog: renaming would leave them describing nothing. Remove them from the catalog
          first to rename.
        </p>
      )}
      {text("ep-path", isOdata ? "Entity set" : "Path", "path", { placeholder: isOdata ? "Orders" : "/v1/orders" })}
      {isOdata && endpoint?.odata_entity_type && (
        <p className="text-xs text-muted-foreground">Entity type {endpoint.odata_entity_type}</p>
      )}
      {!isOdata &&
        text("ep-records", "Records path (blank if the response is the list)", "recordsPath", {
          placeholder: "data.items",
        })}

      <div className="space-y-1">
        <label htmlFor="ep-query" className="text-xs font-medium text-foreground">
          Fixed query parameters (one key=value per line)
        </label>
        <textarea
          id="ep-query"
          rows={2}
          value={form.queryParams}
          onChange={(e) => set({ queryParams: e.target.value })}
          placeholder={isOdata ? "$filter=DocDate ge 2025-01-01" : "status=active"}
          className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs text-foreground"
        />
      </div>

      {!isOdata && (
        <div className="space-y-2">
          <div className="space-y-1">
            <label htmlFor="ep-pagination" className="text-xs font-medium text-foreground">
              Pagination
            </label>
            <Select
              id="ep-pagination"
              value={form.paginationType}
              onChange={(e) => set({ paginationType: e.target.value as PaginationType })}
            >
              {PAGINATION_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {PAGINATION_FIELDS[form.paginationType].map((field) => (
              <div key={field.key} className="space-y-1">
                <label htmlFor={`ep-${field.key}`} className="text-xs font-medium text-foreground">
                  {field.label}
                </label>
                <Input
                  id={`ep-${field.key}`}
                  type={field.numeric ? "number" : "text"}
                  value={form.paginationParams[field.key] ?? ""}
                  onChange={(e) => set({ paginationParams: { ...form.paginationParams, [field.key]: e.target.value } })}
                />
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 gap-2">
        {!isOdata && text("ep-pk", "Primary key fields (comma-separated)", "primaryKey", { placeholder: "id" })}
        {text("ep-incremental", "Incremental field (optional)", "incrementalField", { placeholder: "updatedAt" })}
        {!isOdata && text("ep-total", "Total count path (optional)", "totalPath", { placeholder: "meta.total" })}
      </div>

      <label className="flex items-center gap-2 text-xs text-foreground">
        <input type="checkbox" checked={form.isActive} onChange={(e) => set({ isActive: e.target.checked })} />
        Active — listed in the introspection picker
      </label>

      <div className="flex flex-wrap justify-end gap-2">
        <Button
          type="button"
          variant="secondary"
          disabled={!form.path.trim() || tryEndpoint.isPending}
          onClick={() => tryEndpoint.mutate(toInput(form, isOdata))}
        >
          {tryEndpoint.isPending ? "Trying…" : "Try"}
        </Button>
        <Button type="button" variant="secondary" onClick={onDone}>
          Cancel
        </Button>
        <Button type="button" onClick={handleSave} disabled={save.isPending || !form.name.trim() || !form.path.trim()}>
          {save.isPending ? "Saving…" : "Save"}
        </Button>
      </div>

      {tryEndpoint.error && <p className="text-xs text-error">{tryEndpoint.error.message}</p>}
      {tryEndpoint.data && (
        <TryPanel result={tryEndpoint.data} onUseRecordsPath={(path) => set({ recordsPath: path })} />
      )}
    </div>
  );
}

function TryPanel({ result, onUseRecordsPath }: { result: TryResult; onUseRecordsPath: (path: string) => void }) {
  if (!result.ok) {
    return (
      <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-xs text-error">
        {result.message}
      </div>
    );
  }
  return (
    <div className="space-y-2 rounded-lg bg-muted/40 p-3 text-xs">
      <p className="text-muted-foreground">
        {result.records.length} record{result.records.length === 1 ? "" : "s"} read in {result.stats.requests} request
        {result.stats.requests === 1 ? "" : "s"} ({result.stats.elapsed_ms} ms). These are real values, shown to you
        only — nothing is saved and nothing is sent to an AI provider.
      </p>
      {result.detected_records_path !== null && (
        <div className="flex items-center gap-2 rounded border border-primary/30 bg-primary/10 px-2 py-1 text-foreground">
          <span>
            The records are under <code>{result.detected_records_path}</code>.
          </span>
          <Button
            type="button"
            variant="secondary"
            className="px-2 py-0.5 text-xs"
            onClick={() => onUseRecordsPath(result.detected_records_path ?? "")}
          >
            Use it
          </Button>
        </div>
      )}
      {result.pagination.hints.map((hint) => (
        <p key={hint} className="text-warning">
          {hint}
        </p>
      ))}
      {result.tables.map((table) => (
        <div key={table.name}>
          <p className="font-medium text-foreground">
            {table.name}
            {table.json_path && <span className="font-normal text-muted-foreground"> — from {table.json_path}</span>}
          </p>
          <p className="text-muted-foreground">
            {table.columns.map((c) => `${c.name} (${c.data_type}${c.is_primary_key ? ", key" : ""})`).join(" · ")}
          </p>
        </div>
      ))}
      <details>
        <summary className="text-foreground">First page, raw{result.raw_truncated ? " (truncated)" : ""}</summary>
        <pre className="modern-scrollbar mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-background p-2 font-mono">
          {result.raw}
        </pre>
      </details>
    </div>
  );
}
