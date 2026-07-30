"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useQueryExecs } from "@/hooks/useSqldev";
import { queryExecNameWithDatasource } from "@/lib/sqldev/query-exec-name";
import { cn } from "@/lib/utils/cn";
import { useSqldevTabsStore } from "@/stores/sqldev-tabs";
import type { QueryExec, QueryExecListItem } from "@/types/sqldev";

export function QueryExecTabs({ projectId }: { projectId: number }) {
  const openIds = useSqldevTabsStore((s) => s.openIds);
  const activeId = useSqldevTabsStore((s) => s.activeId);
  const setActiveId = useSqldevTabsStore((s) => s.setActiveId);
  const closeTab = useSqldevTabsStore((s) => s.closeTab);
  // Already fetched by the tree and by the workspace's tab restore, so this is
  // a cache read — it's here so a tab restored on refresh can show its real
  // name immediately instead of flashing "Query #17" until the detail lands.
  const { data: queryExecs } = useQueryExecs(projectId);

  return (
    <div className="modern-scrollbar flex items-center gap-1 overflow-x-auto border-b border-border">
      {openIds.map((id) => (
        <TabButton
          key={id}
          id={id}
          item={queryExecs?.find((queryExec) => queryExec.id === id)}
          active={activeId === id}
          onSelect={() => setActiveId(id)}
          onClose={() => closeTab(id)}
        />
      ))}
    </div>
  );
}

function TabButton({
  id,
  item,
  active,
  onSelect,
  onClose,
}: {
  id: number;
  item: QueryExecListItem | undefined;
  active: boolean;
  onSelect: () => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const cached = queryClient.getQueryData<QueryExec>(["query-exec", id]);
  // A tab sits outside the tree's datasource groups, so it carries the
  // datasource name that gives its number meaning — "Query 1 - Sales DB"
  // (SQL_DEV.md §17).
  const label = queryExecNameWithDatasource(item ?? cached, id);
  // The prompt is what the query is *for*, so it stays as the hover title now
  // that the tab itself is named "Query n" (SQL_DEV.md §17).
  const title = cached?.prompt || undefined;

  return (
    <div
      className={cn(
        "flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm",
        active ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"
      )}
    >
      <button type="button" onClick={onSelect} title={title} className="font-medium">
        {label}
      </button>
      <button type="button" onClick={onClose} aria-label={`Close ${label}`} className="text-xs hover:text-error">
        ✕
      </button>
    </div>
  );
}
