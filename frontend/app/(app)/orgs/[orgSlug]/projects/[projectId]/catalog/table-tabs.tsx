"use client";

import { useQueryClient } from "@tanstack/react-query";
import { cn } from "@/lib/utils/cn";
import { type CatalogTab, useCatalogTabsStore } from "@/stores/catalog-tabs";
import type { DsTable } from "@/types/catalog";

export function TableTabs() {
  const openTabs = useCatalogTabsStore((s) => s.openTabs);
  const activeTab = useCatalogTabsStore((s) => s.activeTab);
  const setActiveTab = useCatalogTabsStore((s) => s.setActiveTab);
  const closeTab = useCatalogTabsStore((s) => s.closeTab);

  return (
    <div className="flex items-center gap-1 overflow-x-auto border-b border-border">
      {openTabs.map((tab) => (
        <TabButton
          key={`${tab.kind}:${tab.id}`}
          tab={tab}
          active={activeTab?.kind === tab.kind && activeTab.id === tab.id}
          onSelect={() => setActiveTab(tab)}
          onClose={() => closeTab(tab)}
        />
      ))}
    </div>
  );
}

function TabButton({
  tab,
  active,
  onSelect,
  onClose,
}: {
  tab: CatalogTab;
  active: boolean;
  onSelect: () => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const cachedTable = queryClient.getQueryData<DsTable>(["catalog-table", tab.id]);
  const label = tab.kind === "dashboard" ? tab.name : (cachedTable?.table_name ?? `Table #${tab.id}`);

  return (
    <div
      className={cn(
        "flex shrink-0 items-center gap-2 border-b-2 px-3 py-2 text-sm",
        active ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"
      )}
    >
      <button type="button" onClick={onSelect} className="font-medium">
        {tab.kind === "dashboard" && "📊 "}
        {label}
      </button>
      <button type="button" onClick={onClose} aria-label="Close tab" className="text-xs hover:text-error">
        ✕
      </button>
    </div>
  );
}
