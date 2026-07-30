"use client";

import { useEffect, useMemo, useState } from "react";
import { StatusPill } from "@/components/ui/status-pill";
import { useArchiveQueryExec, useQueryExecs, useUnarchiveQueryExec } from "@/hooks/useSqldev";
import { cn } from "@/lib/utils/cn";
import { useSqldevTabsStore } from "@/stores/sqldev-tabs";
import { queryExecName, queryExecNameWithDatasource } from "@/lib/sqldev/query-exec-name";
import type { QueryExecListItem, QueryExecStatus } from "@/types/sqldev";
import { NewQueryDialog } from "./new-query-dialog";

const STATUS_TONE: Record<QueryExecStatus, "neutral" | "warning" | "success" | "info" | "error"> = {
  draft: "neutral",
  generated: "info",
  final: "success",
  failed: "error",
};

type View = "active" | "archived";

type Group = { key: string; label: string; items: QueryExecListItem[] };

// Which datasource groups are expanded, remembered per project — same
// localStorage convention as the panel widths and the open tabs.
const EXPANDED_STORAGE_KEY_PREFIX = "sqldev-tree-expanded-";

/** Grouped by datasource *id*, not name — two datasources could share a name,
 * and each has its own "Query n" sequence, so merging them by label would show
 * two Query 1s in one group. */
function groupByDatasource(items: QueryExecListItem[]): Group[] {
  const map = new Map<string, Group>();
  for (const item of items) {
    const key = `ds-${item.datasource}`;
    const group = map.get(key);
    if (group) group.items.push(item);
    else map.set(key, { key, label: item.datasource_name, items: [item] });
  }
  // Queries within a group read in name order — the tree is a table of
  // contents, so Query 1, 2, 3 beats the API's most-recently-updated-first.
  for (const group of map.values()) group.items.sort((a, b) => a.table_seq - b.table_seq);
  return Array.from(map.values());
}

function readExpanded(projectId: number): Record<string, boolean> | null {
  const raw = localStorage.getItem(`${EXPANDED_STORAGE_KEY_PREFIX}${projectId}`);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, boolean>) : null;
  } catch {
    return null;
  }
}

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg
      width="12"
      height="12"
      viewBox="0 0 16 16"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={cn("shrink-0 transition-transform", open && "rotate-90")}
    >
      <path d="M6 4l4 4-4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function SqldevTree({
  projectId,
  onQueryCreated,
}: {
  projectId: number;
  /** Fired after a worksheet is created from the "New query" dialog, in
   * addition to opening its tab — lets the parent switch to the Chat view
   * and kick off "Generate SQL" automatically (SqldevWorkspace). */
  onQueryCreated?: (id: number) => void;
}) {
  const [view, setView] = useState<View>("active");
  const { data: queryExecs, isLoading } = useQueryExecs(projectId, { archived: view === "archived" });
  const [dialogOpen, setDialogOpen] = useState(false);
  const [search, setSearch] = useState("");
  const openQueryExec = useSqldevTabsStore((s) => s.openQueryExec);
  const closeTab = useSqldevTabsStore((s) => s.closeTab);
  const activeId = useSqldevTabsStore((s) => s.activeId);
  const archiveQueryExec = useArchiveQueryExec(projectId);
  const unarchiveQueryExec = useUnarchiveQueryExec(projectId);
  const [actionError, setActionError] = useState<string | null>(null);

  // One filter for both views: "Query 2 - Sales DB" carries the datasource's name
  // as well as the query's, so a single substring test matches a datasource
  // (every query under it) or a query, which is what the box promises.
  const query = search.trim().toLowerCase();
  const visible = useMemo(() => {
    if (!queryExecs) return [];
    if (!query) return queryExecs;
    return queryExecs.filter((item) => queryExecNameWithDatasource(item).toLowerCase().includes(query));
  }, [queryExecs, query]);

  const groups = useMemo(() => groupByDatasource(visible), [visible]);

  // Absent from the map = expanded, so a group that appears after the state
  // was saved (a new datasource) shows its queries rather than hiding them.
  const [collapsedByKey, setCollapsedByKey] = useState<Record<string, boolean>>({});

  useEffect(() => {
    setCollapsedByKey(readExpanded(projectId) ?? {});
  }, [projectId]);

  const persistCollapsed = (next: Record<string, boolean>) => {
    setCollapsedByKey(next);
    localStorage.setItem(`${EXPANDED_STORAGE_KEY_PREFIX}${projectId}`, JSON.stringify(next));
  };

  const toggleGroup = (key: string) => {
    persistCollapsed({ ...collapsedByKey, [key]: !collapsedByKey[key] });
  };

  // Opening a query focuses its datasource: every other group collapses, so the
  // rail shows the queries of the one being worked on and nothing else.
  const handleOpenQuery = (item: QueryExecListItem, groupKey: string) => {
    openQueryExec(item.id);
    persistCollapsed(Object.fromEntries(groups.map((group) => [group.key, group.key !== groupKey])));
  };

  const handleArchive = async (id: number) => {
    setActionError(null);
    try {
      await archiveQueryExec.mutateAsync(id);
      // The tree is the only place that archives now that the worksheet header
      // is gone — leaving its tab open would strand the user on a worksheet
      // the Active tree no longer lists.
      closeTab(id);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to archive worksheet.");
    }
  };

  const handleUnarchive = async (id: number) => {
    setActionError(null);
    try {
      await unarchiveQueryExec.mutateAsync(id);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Failed to unarchive worksheet.");
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex gap-1 rounded-lg bg-muted/40 p-1">
        <ViewButton label="Active" active={view === "active"} onClick={() => setView("active")} />
        <ViewButton label="Archived" active={view === "archived"} onClick={() => setView("archived")} />
        {/* An action, not a third view — it opens the dialog and never takes
            the "active" styling, but it belongs here rather than in a
            full-width button that costs the rail a whole row. */}
        <ViewButton label="+ New" ariaLabel="New query" accent active={false} onClick={() => setDialogOpen(true)} />
      </div>

      <NewQueryDialog
        projectId={projectId}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        onCreated={(id) => {
          openQueryExec(id);
          setDialogOpen(false);
          // A worksheet created from the Archived view would otherwise open a
          // tab for something the tree isn't showing.
          setView("active");
          onQueryCreated?.(id);
        }}
      />

      <input
        type="text"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Search datasources or queries…"
        className="w-full rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
      />

      {actionError && <p className="text-xs text-error">{actionError}</p>}

      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {!isLoading && (!queryExecs || queryExecs.length === 0) && (
        <p className="text-sm text-muted-foreground">
          {view === "archived" ? "No archived queries." : "No queries yet — click “+ New” to start one."}
        </p>
      )}
      {!isLoading && queryExecs && queryExecs.length > 0 && query && visible.length === 0 && (
        <p className="text-sm text-muted-foreground">No queries match “{search}”.</p>
      )}

      {view === "archived"
        ? visible.map((item) => (
            <div
              key={item.id}
              className="flex items-center justify-between gap-2 rounded-md px-2 py-1 text-sm text-foreground"
            >
              <div className="min-w-0">
                {/* Flat list, so the datasource the number belongs to is named
                    here — outside its group, "Query 2" alone is ambiguous. */}
                <p className="truncate">{queryExecNameWithDatasource(item)}</p>
                {item.archived_at && (
                  <p className="truncate text-xs text-muted-foreground">
                    Archived {new Date(item.archived_at).toLocaleDateString()}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => handleUnarchive(item.id)}
                disabled={unarchiveQueryExec.isPending}
                className="shrink-0 text-xs text-primary hover:underline"
              >
                Unarchive
              </button>
            </div>
          ))
        : groups.map((group) => {
            // While searching, a collapsed group would hide its own matches.
            const expanded = query.length > 0 || !collapsedByKey[group.key];
            return (
              <div key={group.key}>
                <button
                  type="button"
                  onClick={() => toggleGroup(group.key)}
                  aria-expanded={expanded}
                  className="mb-1 flex w-full items-center gap-1.5 rounded-md px-1 py-0.5 text-left text-xs font-medium uppercase tracking-wide text-muted-foreground hover:text-foreground"
                >
                  <ChevronIcon open={expanded} />
                  <span className="min-w-0 flex-1 truncate">{group.label}</span>
                  <span className="shrink-0 tabular-nums opacity-60">{group.items.length}</span>
                </button>
                {expanded && (
                  <div className="space-y-0.5">
                    {group.items.map((item) => (
                      <div
                        key={item.id}
                        className={cn(
                          "group flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-muted",
                          item.id === activeId ? "bg-muted font-medium text-foreground" : "text-foreground"
                        )}
                      >
                        {/* Just "Query 1" — the group header right above already
                            names the datasource the number counts within. */}
                        <button
                          type="button"
                          onClick={() => handleOpenQuery(item, group.key)}
                          className="min-w-0 flex-1 truncate text-left"
                        >
                          {queryExecName(item)}
                        </button>
                        <StatusPill tone={STATUS_TONE[item.status]}>{item.status}</StatusPill>
                        <button
                          type="button"
                          aria-label={`Archive ${queryExecName(item)}`}
                          onClick={() => handleArchive(item.id)}
                          className="hidden shrink-0 text-xs text-muted-foreground hover:text-error group-hover:inline"
                        >
                          Archive
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
    </div>
  );
}

function ViewButton({
  label,
  active,
  onClick,
  ariaLabel,
  accent,
}: {
  label: string;
  active: boolean;
  onClick: () => void;
  ariaLabel?: string;
  /** Reads as an action rather than a view to switch to. */
  accent?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={ariaLabel}
      onClick={onClick}
      className={cn(
        "flex-1 rounded-md px-2 py-1 text-xs font-medium transition-colors",
        active
          ? "bg-background text-foreground shadow-sm"
          : accent
            ? "text-primary hover:bg-background/60"
            : "text-muted-foreground hover:text-foreground"
      )}
    >
      {label}
    </button>
  );
}
