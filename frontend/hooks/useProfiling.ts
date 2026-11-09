import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ActionResult, triggerProfile, triggerProfileAll } from "@/lib/actions/catalog";
import { getProjectProfiling } from "@/lib/actions/profiling";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProjectProfiling(
  projectId: number,
  datasourceIds: number[],
  options?: { refetchInterval?: number | false }
) {
  const datasourceKey = [...datasourceIds].sort((a, b) => a - b);
  return useQuery({
    queryKey: ["project-profiling", projectId, datasourceKey],
    queryFn: () => getProjectProfiling(projectId, datasourceKey).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

/** Profiling runs in the background (Celery): these only queue it, then
 * invalidate what will change once it lands. */
function useInvalidateProfiling(projectId: number) {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: ["project-profiling", projectId] });
    queryClient.invalidateQueries({ queryKey: ["catalog-tables"] });
    queryClient.invalidateQueries({ queryKey: ["catalog-table"] });
    queryClient.invalidateQueries({ queryKey: ["catalog-dashboard"] });
    queryClient.invalidateQueries({ queryKey: ["project-quality", projectId] });
  };
}

export function useProfileTable(projectId: number) {
  const invalidate = useInvalidateProfiling(projectId);
  return useMutation({
    mutationFn: (tableId: number) => triggerProfile(tableId).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useProfileDatasource(projectId: number) {
  const invalidate = useInvalidateProfiling(projectId);
  return useMutation({
    mutationFn: ({ datasourceId, scope }: { datasourceId: number; scope: "all" | "unprofiled" }) =>
      triggerProfileAll(datasourceId, scope).then(unwrap),
    onSuccess: invalidate,
  });
}
