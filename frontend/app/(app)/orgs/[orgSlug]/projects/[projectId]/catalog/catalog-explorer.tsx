"use client";

import { useSearchParams } from "next/navigation";
import { useEffect } from "react";
import { useDatasources } from "@/hooks/useCatalog";
import { useCatalogTabsStore } from "@/stores/catalog-tabs";
import { CatalogTree } from "./catalog-tree";
import { DatasourceDashboardTab } from "./datasource-dashboard-tab";
import { TableDetailTab } from "./table-detail-tab";
import { TableTabs } from "./table-tabs";

export function CatalogExplorer({ projectId }: { projectId: number }) {
  const activeTab = useCatalogTabsStore((s) => s.activeTab);
  const openTabs = useCatalogTabsStore((s) => s.openTabs);
  const openTable = useCatalogTabsStore((s) => s.openTable);
  const openDashboard = useCatalogTabsStore((s) => s.openDashboard);
  const searchParams = useSearchParams();
  const { data: datasources } = useDatasources(projectId);

  // Deep-link support for AI Logs' "Scope" links (?openTable=/?openDatasource=)
  // — this tree is otherwise purely client-state-driven (no per-item route),
  // so a fresh browser tab needs this to land on the right table/dashboard.
  useEffect(() => {
    const tableId = searchParams.get("openTable");
    if (tableId) openTable(Number(tableId));
  }, [searchParams, openTable]);

  useEffect(() => {
    const datasourceId = searchParams.get("openDatasource");
    if (!datasourceId || !datasources) return;
    const datasource = datasources.find((d) => d.id === Number(datasourceId));
    if (datasource) openDashboard(datasource.id, datasource.name);
  }, [searchParams, datasources, openDashboard]);

  return (
    <div className="flex h-full gap-4">
      <div className="w-64 shrink-0 overflow-y-auto border-r border-border pr-4">
        <CatalogTree projectId={projectId} />
      </div>
      <div className="flex flex-1 flex-col overflow-hidden">
        {openTabs.length === 0 ? (
          <p className="text-sm text-muted-foreground">Select a datasource or table from the tree to get started.</p>
        ) : (
          <>
            <TableTabs />
            {activeTab?.kind === "table" && <TableDetailTab tableId={activeTab.id} />}
            {activeTab?.kind === "dashboard" && <DatasourceDashboardTab datasourceId={activeTab.id} />}
          </>
        )}
      </div>
    </div>
  );
}
