"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import { useTables } from "@/hooks/useCatalog";
import { useQueryExec, useSuggestQueryExecTables, useUpdateQueryExec } from "@/hooks/useSqldev";
import { cn } from "@/lib/utils/cn";
import type { DocumentationStatus } from "@/types/catalog";
import { usePersistentFlag } from "./use-persistent-flag";

const READINESS_TONE: Record<DocumentationStatus, "neutral" | "warning" | "success"> = {
  not_started: "neutral",
  draft: "warning",
  ready: "success",
};

const EXPLAINER_STORAGE_KEY = "sqldev-relevant-tables-explainer";

function InfoIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.3" />
      <path d="M8 7.2v4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      <circle cx="8" cy="4.9" r="0.85" fill="currentColor" />
    </svg>
  );
}

/** Right-rail panel for the active worksheet: the curated subset of the
 * datasource's tables the chat agent is actually shown (SQL_DEV.md §3.1) —
 * AI-seeded on first generate, freely add/removable here afterward, so a
 * large datasource never has to put every table's every column in front of
 * the LLM on every turn. */
export function RelevantTablesPanel({
  queryExecId,
  projectId,
  onInsert,
}: {
  queryExecId: number;
  projectId: number;
  /** Drops the table's qualified name into the SQL editor. Absent when no
   * editor is mounted, which is what turns the drag/double-click affordances
   * off rather than letting them fail silently. */
  onInsert?: (text: string) => void;
}) {
  const { data: queryExec } = useQueryExec(queryExecId);
  const { data: allTables } = useTables(queryExec?.datasource ?? 0, { enabled: !!queryExec });
  const update = useUpdateQueryExec(queryExecId, projectId);
  const suggest = useSuggestQueryExecTables(queryExecId, projectId);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState("");
  const [suggestError, setSuggestError] = useState<string | null>(null);
  // Reads once and stays hidden: it explains the panel, which you only need
  // the first few times you meet it.
  const [showExplainer, setShowExplainer] = usePersistentFlag(EXPLAINER_STORAGE_KEY, true);

  const selectedIds = useMemo(() => new Set(queryExec?.relevant_tables ?? []), [queryExec?.relevant_tables]);

  const candidates = useMemo(() => {
    if (!allTables) return [];
    const q = search.trim().toLowerCase();
    return allTables
      .filter((t) => !selectedIds.has(t.id))
      .filter((t) => !q || `${t.schema_name}.${t.table_name}`.toLowerCase().includes(q))
      .slice(0, 50);
  }, [allTables, selectedIds, search]);

  if (!queryExec) return null;

  const currentIds = queryExec.relevant_tables;

  const removeTable = (tableId: number) => {
    update.mutate({ relevant_tables: currentIds.filter((id) => id !== tableId) });
  };

  const addTable = (tableId: number) => {
    update.mutate({ relevant_tables: [...currentIds, tableId] });
    setSearch("");
  };

  const handleSuggest = async () => {
    setSuggestError(null);
    try {
      await suggest.mutateAsync();
    } catch (e) {
      setSuggestError(e instanceof Error ? e.message : "Failed to suggest relevant tables.");
    }
  };

  return (
    <div className="flex h-full flex-col gap-2 overflow-hidden">
      <div className="flex shrink-0 items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          {queryExec.relevant_tables_detail.length} table{queryExec.relevant_tables_detail.length === 1 ? "" : "s"} in
          context
        </p>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => setShowExplainer(!showExplainer)}
            aria-expanded={showExplainer}
            aria-label={showExplainer ? "Hide what relevant tables are for" : "What are relevant tables for?"}
            title={showExplainer ? "Hide the explanation" : "What is this for?"}
            className={cn(
              "rounded-md p-1 transition-colors hover:bg-muted",
              showExplainer ? "text-primary" : "text-muted-foreground hover:text-foreground"
            )}
          >
            <InfoIcon />
          </button>
          <Button
            variant="secondary"
            className="shrink-0 px-2 py-1 text-xs"
            onClick={handleSuggest}
            disabled={suggest.isPending}
          >
            {suggest.isPending ? "Suggesting…" : "Suggest with AI"}
          </Button>
        </div>
      </div>

      {suggestError && <p className="shrink-0 text-xs text-error">{suggestError}</p>}

      {showExplainer && (
        <p className="shrink-0 text-xs text-muted-foreground">
          Only these tables (and their documented columns) are shown to the AI when drafting or refining SQL — keep the
          list narrow so the request stays fast and within the provider&apos;s limits.
          {onInsert && " Drag a table into the editor, or double-click it, to insert its name."}
        </p>
      )}

      <div className="modern-scrollbar min-h-0 flex-1 space-y-1 overflow-y-auto">
        {queryExec.relevant_tables_detail.length === 0 && (
          <p className="rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
            No tables selected yet. Click &ldquo;Suggest with AI&rdquo; once a prompt is set, or add tables manually
            below.
          </p>
        )}
        {queryExec.relevant_tables_detail.map((t) => {
          const qualifiedName = `${t.schema_name}.${t.table_name}`;
          return (
            <div
              key={t.id}
              // Same insert convention as the Studio object tree: double-click
              // to insert, and draggable onto either editor. `text/plain` is
              // what CodeMirror's own drop handler reads, so Studio needs no
              // extra wiring.
              draggable={!!onInsert}
              onDragStart={(e) => {
                e.dataTransfer.setData("text/plain", qualifiedName);
                e.dataTransfer.effectAllowed = "copy";
              }}
              onDoubleClick={() => onInsert?.(qualifiedName)}
              title={onInsert ? `Double-click or drag to insert "${qualifiedName}"` : undefined}
              className={cn(
                "flex items-center justify-between gap-2 rounded-md border border-border px-2 py-1.5",
                onInsert && "cursor-grab select-none hover:border-primary/60 hover:bg-muted/40 active:cursor-grabbing"
              )}
            >
              <div className="min-w-0">
                <p className="truncate text-xs font-medium text-foreground">{qualifiedName}</p>
                {t.description && <p className="truncate text-xs text-muted-foreground">{t.description}</p>}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <StatusPill tone={READINESS_TONE[t.documentation_status]}>{t.documentation_status.replace("_", " ")}</StatusPill>
                <button
                  type="button"
                  onClick={() => removeTable(t.id)}
                  aria-label={`Remove ${qualifiedName}`}
                  className="rounded px-1 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  ×
                </button>
              </div>
            </div>
          );
        })}
      </div>

      <div className="shrink-0 border-t border-border pt-2">
        {!adding ? (
          <Button variant="secondary" className="w-full text-xs" onClick={() => setAdding(true)}>
            + Add table
          </Button>
        ) : (
          <div className="space-y-2">
            <Input
              autoFocus
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search tables…"
              className="text-xs"
            />
            <div className="modern-scrollbar max-h-40 space-y-0.5 overflow-y-auto">
              {candidates.length === 0 && <p className="text-xs text-muted-foreground">No matching tables.</p>}
              {candidates.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => addTable(t.id)}
                  className="flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-xs text-foreground hover:bg-muted"
                >
                  <span className="truncate">
                    {t.schema_name}.{t.table_name}
                  </span>
                  <StatusPill tone={READINESS_TONE[t.documentation_status]}>{t.documentation_status.replace("_", " ")}</StatusPill>
                </button>
              ))}
            </div>
            <Button
              variant="secondary"
              className="w-full text-xs"
              onClick={() => {
                setAdding(false);
                setSearch("");
              }}
            >
              Done
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
