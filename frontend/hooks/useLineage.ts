import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  getProjectLineage,
  getSourceRoutine,
  scanDatasourceRoutines,
} from "@/lib/actions/lineage";

/** Server Actions return {ok:false,error} instead of throwing (avoids Next.js
 * redacting thrown-error messages in production) — this unwraps that into the
 * throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProjectLineage(projectId: number) {
  return useQuery({
    queryKey: ["project-lineage", projectId],
    queryFn: () => getProjectLineage(projectId).then(unwrap),
    // A routine scan runs in the background: poll while one is pending so its
    // result shows up without a manual refresh.
    refetchInterval: (query) =>
      query.state.data?.routine_scans?.some((scan) => scan.status === "queued" || scan.status === "running")
        ? 3000
        : false,
  });
}

export function useSourceRoutine(routineId: number | null) {
  return useQuery({
    queryKey: ["source-routine", routineId],
    queryFn: () => getSourceRoutine(routineId as number).then(unwrap),
    enabled: routineId !== null,
  });
}

export function useScanRoutines(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (datasourceId: number) => scanDatasourceRoutines(datasourceId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["project-lineage", projectId] }),
  });
}
