import { create } from "zustand";

export type CatalogTab =
  | { kind: "table"; id: number }
  | { kind: "dashboard"; id: number; name: string };

function tabsEqual(a: CatalogTab, b: CatalogTab): boolean {
  return a.kind === b.kind && a.id === b.id;
}

type CatalogTabsState = {
  openTabs: CatalogTab[];
  activeTab: CatalogTab | null;
  openTable: (tableId: number) => void;
  openDashboard: (datasourceId: number, name: string) => void;
  closeTab: (tab: CatalogTab) => void;
  setActiveTab: (tab: CatalogTab) => void;
};

export const useCatalogTabsStore = create<CatalogTabsState>((set, get) => ({
  openTabs: [],
  activeTab: null,
  openTable: (tableId) => {
    const tab: CatalogTab = { kind: "table", id: tableId };
    const { openTabs } = get();
    const exists = openTabs.some((t) => tabsEqual(t, tab));
    set({ openTabs: exists ? openTabs : [...openTabs, tab], activeTab: tab });
  },
  openDashboard: (datasourceId, name) => {
    const tab: CatalogTab = { kind: "dashboard", id: datasourceId, name };
    const { openTabs } = get();
    const exists = openTabs.some((t) => tabsEqual(t, tab));
    set({
      openTabs: exists ? openTabs.map((t) => (tabsEqual(t, tab) ? tab : t)) : [...openTabs, tab],
      activeTab: tab,
    });
  },
  closeTab: (tab) => {
    const { openTabs, activeTab } = get();
    const closedIndex = openTabs.findIndex((t) => tabsEqual(t, tab));
    const remaining = openTabs.filter((t) => !tabsEqual(t, tab));
    let nextActive = activeTab;
    if (activeTab && tabsEqual(activeTab, tab)) {
      nextActive = remaining[closedIndex] ?? remaining[closedIndex - 1] ?? null;
    }
    set({ openTabs: remaining, activeTab: nextActive });
  },
  setActiveTab: (tab) => set({ activeTab: tab }),
}));
