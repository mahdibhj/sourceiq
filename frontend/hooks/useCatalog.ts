import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  approveAllDescriptions,
  createQueryConfig,
  createRelation,
  deleteSmallTables,
  getCatalogDataExport,
  getDatasourceDashboard,
  getPendingDescriptions,
  getSchemaPreview,
  getSmallTablesCount,
  getTable,
  importRelations,
  listDatasourcesForProject,
  listQueryConfigs,
  listRelations,
  listTables,
  quickPreviewTable,
  triggerIntrospect,
  triggerNarrateColumn,
  triggerNarrateDatasource,
  triggerNarrateDatasourceColumns,
  triggerNarrateTable,
  triggerNarrateTableColumns,
  triggerNarrateTables,
  triggerProfile,
  triggerProfileAll,
  updateColumn,
  updateDatasourceDescription,
  updateRelation,
  updateTable,
  validateAllRelations,
} from "@/lib/actions/catalog";
import type { TableRef } from "@/types/catalog";

/** Server Actions return {ok:false,error} instead of throwing (avoids Next.js
 * redacting thrown-error messages in production) — this unwraps that into the
 * throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

// `enabled`: a caller that isn't showing a datasource picker yet
// must not prime this cache. The Charters dialog (always mounted on the Agents
// Studio list page, just closed) used to fetch on mount, so an empty list got
// cached for the shared query key; navigating to Agents Workspace within the
// 10s default staleTime then served that empty list and the Data Source picker
// showed "No data sources yet" for a project that had one.
export function useDatasources(projectId: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["catalog-datasources", projectId],
    queryFn: () => listDatasourcesForProject(projectId).then(unwrap),
    enabled: options?.enabled ?? true,
  });
}

export function useTables(
  datasourceId: number,
  options?: { enabled?: boolean; refetchInterval?: number | false }
) {
  return useQuery({
    queryKey: ["catalog-tables", datasourceId],
    queryFn: () => listTables(datasourceId).then(unwrap),
    enabled: options?.enabled ?? true,
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useSchemaPreview(datasourceId: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["catalog-schema-preview", datasourceId],
    queryFn: () => getSchemaPreview(datasourceId).then(unwrap),
    enabled: options?.enabled ?? true,
    staleTime: 0, // always re-read the live schema when the picker opens
  });
}

// Powers Agents Workspace execution view's Catalog Data Filter — the same export "See all data" already fetches (real
// ids/names/descriptions), reused here so the Filter's "real data of
// filtered elements" doesn't need a new backend endpoint. `groups.join(",")`
// in the query key so switching which groups are enabled on a node
// correctly refetches instead of serving a stale cache entry for a
// different group set.
export function useCatalogDataExport(datasourceId: number, groups: string[], options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["catalog-data-export", datasourceId, groups.join(",")],
    queryFn: () => getCatalogDataExport(datasourceId, groups).then(unwrap),
    enabled: (options?.enabled ?? true) && groups.length > 0,
  });
}

// Fetches *several distinct* Catalog Data group-sets' exports at once
// (Incremental Variables' Executor preview can reference several different Catalog Data related-item steps, each
// with its own whole configured `catalog_data_groups`, not just one).
// `useQueries` (not several `useQuery` calls) since `groupSets` can vary in
// length across renders — same reason useGetAnswerResultsAtIterations uses
// useQueries. Same query key shape (`groups.join(",")`) as the singular
// useCatalogDataExport above, per group-set, so a group-set already fetched
// there is served from cache instead of refetched here.
export function useCatalogDataExportsForGroups(
  datasourceId: number,
  groupSets: string[][],
  options?: { enabled?: boolean }
) {
  return useQueries({
    queries: groupSets.map((groups) => ({
      queryKey: ["catalog-data-export", datasourceId, groups.join(",")],
      queryFn: () => getCatalogDataExport(datasourceId, groups).then(unwrap),
      enabled: (options?.enabled ?? true) && groups.length > 0,
    })),
  });
}

export function useDatasourceDashboard(datasourceId: number, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["catalog-dashboard", datasourceId],
    queryFn: () => getDatasourceDashboard(datasourceId).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function usePendingDescriptions(datasourceId: number, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["catalog-pending-descriptions", datasourceId],
    queryFn: () => getPendingDescriptions(datasourceId).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useTable(tableId: number | null, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["catalog-table", tableId],
    queryFn: () => getTable(tableId as number).then(unwrap),
    enabled: tableId !== null,
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useRelations(tableId: number | null) {
  return useQuery({
    queryKey: ["catalog-relations", tableId],
    queryFn: () => listRelations(tableId as number).then(unwrap),
    enabled: tableId !== null,
  });
}

export function useQueryConfigs(datasourceId: number | null) {
  return useQuery({
    queryKey: ["catalog-query-configs", datasourceId],
    queryFn: () => listQueryConfigs(datasourceId as number).then(unwrap),
    enabled: datasourceId !== null,
  });
}

export function useUpdateTable(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof updateTable>[1]) => updateTable(tableId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions"] });
    },
  });
}

export function useUpdateColumn(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ columnId, input }: { columnId: number; input: Parameters<typeof updateColumn>[1] }) =>
      updateColumn(columnId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions"] });
    },
  });
}

export function useTriggerIntrospect(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (tables: TableRef[]) => triggerIntrospect(datasourceId, tables).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
    },
  });
}

export function useSmallTablesCount(datasourceId: number, maxRows: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["catalog-small-tables-count", datasourceId, maxRows],
    queryFn: () => getSmallTablesCount(datasourceId, maxRows).then(unwrap),
    enabled: options?.enabled ?? true,
  });
}

export function useDeleteSmallTables(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (maxRows: number) => deleteSmallTables(datasourceId, maxRows).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-small-tables-count", datasourceId] });
    },
  });
}

export function useApproveAllDescriptions(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => approveAllDescriptions(datasourceId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
    },
  });
}

export function useTriggerProfile(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => triggerProfile(tableId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
    },
  });
}

export function useQuickPreviewTable() {
  return useMutation({
    mutationFn: (tableId: number) => quickPreviewTable(tableId).then(unwrap),
  });
}

export function useTriggerProfileAll(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (scope: "all" | "unprofiled") => triggerProfileAll(datasourceId, scope).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
    },
  });
}

export function useUpdateDatasourceDescription(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof updateDatasourceDescription>[1]) =>
      updateDatasourceDescription(datasourceId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-datasources"] });
    },
  });
}

export function useTriggerNarrateDatasource(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => triggerNarrateDatasource(datasourceId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
    },
  });
}

export function useTriggerNarrateTables(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (force: boolean) => triggerNarrateTables(datasourceId, force).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions", datasourceId] });
    },
  });
}

export function useTriggerNarrateDatasourceColumns(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (force: boolean) => triggerNarrateDatasourceColumns(datasourceId, force).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-tables", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard", datasourceId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions", datasourceId] });
    },
  });
}

export function useTriggerNarrateTable(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => triggerNarrateTable(tableId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions"] });
    },
  });
}

export function useTriggerNarrateTableColumns(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => triggerNarrateTableColumns(tableId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions"] });
    },
  });
}

export function useTriggerNarrateColumn(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (columnId: number) => triggerNarrateColumn(columnId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-pending-descriptions"] });
    },
  });
}

export function useCreateRelation(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof createRelation>[0]) => createRelation(input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-relations", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
    },
  });
}

export function useUpdateRelation(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ relationId, input }: { relationId: number; input: Parameters<typeof updateRelation>[1] }) =>
      updateRelation(relationId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-relations", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
    },
  });
}

export function useValidateAllRelations(tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => validateAllRelations(tableId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-relations", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
      queryClient.invalidateQueries({ queryKey: ["catalog-dashboard"] });
    },
  });
}

export function useImportRelations(datasourceId: number, tableId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (formData: FormData) => importRelations(datasourceId, formData).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-relations", tableId] });
    },
  });
}

export function useCreateQueryConfig(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof createQueryConfig>[1]) => createQueryConfig(datasourceId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["catalog-query-configs", datasourceId] });
    },
  });
}
