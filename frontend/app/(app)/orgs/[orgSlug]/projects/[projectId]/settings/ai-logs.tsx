"use client";

import { useEffect, useState } from "react";
import { Dialog } from "@/components/ui/dialog";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { SortableTh, sortRows, useTableSort } from "@/components/ui/table-sort";
import { listLLMLogFilterOptions, listLLMLogs } from "@/lib/actions/llm";
import type { LLMCallLog, LLMCallLogFilterOptions, LLMCallLogFilters } from "@/types/llm";

const EMPTY_FILTERS: LLMCallLogFilters = {};

type SortKey = "created_at" | "task_name" | "scope" | "provider" | "tokens" | "duration_ms" | "triggered_by" | "status";

// Sorting here reorders the rows the server returned, which is a capped slice
// when `total > logs.length` (the footer says so) — narrow the filters to sort
// over the real set, same as reading it.
const SORT_ACCESSORS = {
  created_at: (l: LLMCallLog) => l.created_at,
  task_name: (l: LLMCallLog) => l.task_name,
  scope: (l: LLMCallLog) => l.scope_name ?? l.scope_type,
  provider: (l: LLMCallLog) => `${l.provider} / ${l.model ?? ""}`,
  // The cell shows prompt/completion; total is what a reader is comparing.
  tokens: (l: LLMCallLog) => (l.prompt_tokens ?? 0) + (l.completion_tokens ?? 0),
  duration_ms: (l: LLMCallLog) => l.duration_ms,
  triggered_by: (l: LLMCallLog) => l.triggered_by_username,
  status: (l: LLMCallLog) => l.status,
};

export function AILogs({ projectId, logs: initialLogs }: { projectId: number; logs: LLMCallLog[] }) {
  const [logs, setLogs] = useState(initialLogs);
  const [total, setTotal] = useState(initialLogs.length);
  const [filters, setFilters] = useState<LLMCallLogFilters>(EMPTY_FILTERS);
  const [filterOptions, setFilterOptions] = useState<LLMCallLogFilterOptions>({ task_names: [], triggered_by: [] });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<LLMCallLog | null>(null);
  const { sort, toggleSort } = useTableSort<SortKey>();

  useEffect(() => {
    listLLMLogFilterOptions(projectId).then((result) => {
      if (result.ok) setFilterOptions(result.data);
    });
  }, [projectId]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    listLLMLogs(projectId, filters).then((result) => {
      if (cancelled) return;
      setLoading(false);
      if (!result.ok) {
        setError(result.error);
        return;
      }
      setLogs(result.data.results);
      setTotal(result.data.count);
    });
    return () => {
      cancelled = true;
    };
  }, [projectId, filters]);

  const hasActiveFilters = Object.values(filters).some((v) => v !== undefined && v !== "");

  const updateFilter = <K extends keyof LLMCallLogFilters>(key: K, value: LLMCallLogFilters[K]) => {
    setFilters((f) => ({ ...f, [key]: value }));
  };

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Every AI Documentation call is logged here — task, scope, provider/model, tokens, latency, and outcome. Click
        a row to inspect the full prompt/response.
      </p>

      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-muted/30 p-3">
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">From</label>
          <input
            type="date"
            value={filters.date_from ?? ""}
            onChange={(e) => updateFilter("date_from", e.target.value || undefined)}
            className="rounded-lg border border-border bg-background px-2 py-1.5 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">To</label>
          <input
            type="date"
            value={filters.date_to ?? ""}
            onChange={(e) => updateFilter("date_to", e.target.value || undefined)}
            className="rounded-lg border border-border bg-background px-2 py-1.5 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Task</label>
          <Select value={filters.task_name ?? ""} onChange={(e) => updateFilter("task_name", e.target.value || undefined)} className="w-44">
            <option value="">All tasks</option>
            {filterOptions.task_names.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Provider</label>
          <Select
            value={filters.provider ?? ""}
            onChange={(e) => updateFilter("provider", (e.target.value || undefined) as LLMCallLogFilters["provider"])}
            className="w-36"
          >
            <option value="">All providers</option>
            <option value="claude">Claude</option>
            <option value="chatgpt">ChatGPT</option>
          </Select>
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">By</label>
          <Select
            value={filters.triggered_by ?? ""}
            onChange={(e) => updateFilter("triggered_by", e.target.value ? Number(e.target.value) : undefined)}
            className="w-36"
          >
            <option value="">Anyone</option>
            {filterOptions.triggered_by.map((u) => (
              <option key={u.id} value={u.id}>
                {u.username}
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label className="text-xs font-medium text-muted-foreground">Status</label>
          <Select
            value={filters.status ?? ""}
            onChange={(e) => updateFilter("status", (e.target.value || undefined) as LLMCallLogFilters["status"])}
            className="w-32"
          >
            <option value="">All</option>
            <option value="success">Success</option>
            <option value="failure">Failure</option>
          </Select>
        </div>
        {hasActiveFilters && (
          <button
            type="button"
            onClick={() => setFilters(EMPTY_FILTERS)}
            className="text-sm text-muted-foreground hover:text-foreground hover:underline"
          >
            Clear filters
          </button>
        )}
      </div>

      {error && <p className="text-sm text-error">{error}</p>}

      {!loading && logs.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {hasActiveFilters ? "No AI calls match these filters." : "No AI calls logged yet for this project."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted text-left text-muted-foreground">
              <tr>
                <SortableTh sortKey="created_at" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  When
                </SortableTh>
                <SortableTh sortKey="task_name" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Task
                </SortableTh>
                <SortableTh sortKey="scope" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Scope
                </SortableTh>
                <SortableTh sortKey="provider" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Provider / model
                </SortableTh>
                <SortableTh sortKey="tokens" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Tokens
                </SortableTh>
                <SortableTh sortKey="duration_ms" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Duration
                </SortableTh>
                <SortableTh sortKey="triggered_by" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  By
                </SortableTh>
                <SortableTh sortKey="status" sort={sort} onToggle={toggleSort} className="px-3 py-2 font-medium">
                  Status
                </SortableTh>
              </tr>
            </thead>
            <tbody className={loading ? "opacity-50" : undefined}>
              {sortRows(logs, sort, SORT_ACCESSORS).map((log) => (
                <tr key={log.id} className="cursor-pointer border-t border-border hover:bg-muted" onClick={() => setSelected(log)}>
                  <td className="px-3 py-2 text-muted-foreground">{new Date(log.created_at).toLocaleString()}</td>
                  <td className="px-3 py-2 font-medium text-foreground">{log.task_name}</td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {log.scope_url ? (
                      <a
                        href={log.scope_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        className="text-primary hover:underline"
                      >
                        {log.scope_name ?? `${log.scope_type} #${log.scope_id}`}
                      </a>
                    ) : log.scope_type ? (
                      log.scope_name ?? `${log.scope_type} #${log.scope_id} (deleted)`
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {log.provider} / {log.model || "—"}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {log.prompt_tokens ?? "—"} / {log.completion_tokens ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {log.duration_ms !== null ? `${log.duration_ms}ms` : "—"}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{log.triggered_by_username ?? "—"}</td>
                  <td className="px-3 py-2">
                    <StatusPill tone={log.status === "success" ? "success" : "error"}>{log.status}</StatusPill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > logs.length && (
        <p className="text-xs text-muted-foreground">
          Showing {logs.length} of {total} matching calls — narrow the filters above to see more specific results.
        </p>
      )}

      {selected && (
        <Dialog open onOpenChange={(open) => !open && setSelected(null)} title={`${selected.task_name} — ${selected.status}`}>
          <div className="max-h-[70vh] space-y-4 overflow-y-auto">
            {selected.error_message && (
              <div className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
                {selected.error_message}
              </div>
            )}
            <div>
              <p className="mb-1 text-xs font-medium text-muted-foreground">Prompt</p>
              <pre className="whitespace-pre-wrap rounded-lg border border-border bg-muted p-3 text-xs text-foreground">
                {selected.prompt}
              </pre>
            </div>
            {selected.response && (
              <div>
                <p className="mb-1 text-xs font-medium text-muted-foreground">Response</p>
                <pre className="whitespace-pre-wrap rounded-lg border border-border bg-muted p-3 text-xs text-foreground">
                  {selected.response}
                </pre>
              </div>
            )}
          </div>
        </Dialog>
      )}
    </div>
  );
}
