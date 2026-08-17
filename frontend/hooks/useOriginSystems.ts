import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  assignOriginSystem,
  captureOriginSystem,
  deleteOriginSystem,
  listOriginSystemTables,
  listOriginSystems,
  previewOriginSystemMatch,
  saveOriginSystem,
  unassignOriginSystem,
} from "@/lib/actions/originSystems";
import type { OriginSystem, OriginSystemMatch, OriginSystemTable } from "@/types/originSystems";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useOriginSystems() {
  return useQuery<OriginSystem[]>({
    queryKey: ["origin-systems"],
    queryFn: () => listOriginSystems().then(unwrap),
  });
}

export function useOriginSystemTables(originSystemId: number | null) {
  return useQuery<OriginSystemTable[]>({
    queryKey: ["origin-system-tables", originSystemId],
    queryFn: () => listOriginSystemTables(originSystemId as number).then(unwrap),
    enabled: originSystemId !== null,
  });
}

export function useSaveOriginSystem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ formData, originSystemId }: { formData: FormData; originSystemId?: number }) =>
      saveOriginSystem(formData, originSystemId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["origin-systems"] }),
  });
}

export function useDeleteOriginSystem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (originSystemId: number) => deleteOriginSystem(originSystemId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["origin-systems"] }),
  });
}

export function useCaptureOriginSystem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ originSystemId, datasourceId }: { originSystemId: number; datasourceId: number }) =>
      captureOriginSystem(originSystemId, datasourceId).then(unwrap),
    onSuccess: (_data, variables) => {
      queryClient.invalidateQueries({ queryKey: ["origin-systems"] });
      queryClient.invalidateQueries({ queryKey: ["origin-system-tables", variables.originSystemId] });
    },
  });
}

/** The dry run behind the datasource drawer's picker — it must not write, so it
 * is a query keyed on the pair, not a mutation. */
export function useOriginSystemMatch(datasourceId: number | null, originSystemId: number | null) {
  return useQuery<OriginSystemMatch>({
    queryKey: ["origin-system-match", datasourceId, originSystemId],
    queryFn: () => previewOriginSystemMatch(datasourceId as number, originSystemId as number).then(unwrap),
    enabled: datasourceId !== null && originSystemId !== null,
  });
}

export function useAssignOriginSystem(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ datasourceId, originSystemId }: { datasourceId: number; originSystemId: number }) =>
      assignOriginSystem(datasourceId, originSystemId).then(unwrap),
    onSuccess: () => {
      // The import rewrote the catalogue, so both lists are stale.
      queryClient.invalidateQueries({ queryKey: ["datasources", projectId] });
      queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
    },
  });
}

export function useUnassignOriginSystem(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (datasourceId: number) => unassignOriginSystem(datasourceId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["datasources", projectId] }),
  });
}
