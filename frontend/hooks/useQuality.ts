import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  createQualityRule,
  deleteQualityRule,
  getProjectQuality,
  getQualityChecks,
  runDatasourceQualityChecks,
  runQualityRule,
  updateQualityRule,
} from "@/lib/actions/quality";
import type { QualityRuleInput, QualityRuleUpdate } from "@/types/quality";

/** Server Actions return {ok:false,error} instead of throwing (avoids Next.js
 * redacting thrown-error messages in production) — this unwraps that into the
 * throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProjectQuality(projectId: number, datasourceIds: number[] = []) {
  // Sorted so the same selection in a different click order shares a cache entry.
  const ids = [...datasourceIds].sort((a, b) => a - b);
  return useQuery({
    queryKey: ["project-quality", projectId, ids.join(",")],
    queryFn: () => getProjectQuality(projectId, ids).then(unwrap),
  });
}

function sortedIds(datasourceIds: number[]) {
  return [...datasourceIds].sort((a, b) => a - b).join(",");
}

/** Rules with their latest result + relations with their orphan status.
 * `refetchInterval` lets the screen poll while a queued "run all" completes. */
export function useQualityChecks(
  projectId: number,
  datasourceIds: number[] = [],
  options?: { refetchInterval?: number | false }
) {
  const key = sortedIds(datasourceIds);
  return useQuery({
    queryKey: ["quality-checks", projectId, key],
    queryFn: () => getQualityChecks(projectId, key ? key.split(",").map(Number) : []).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

/** Everything a rule change or a run can move: the rules/results and the
 * `checks` summary of the findings endpoint. */
function useInvalidateQuality(projectId: number) {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: ["quality-checks", projectId] });
    queryClient.invalidateQueries({ queryKey: ["project-quality", projectId] });
  };
}

export function useCreateQualityRule(projectId: number) {
  const invalidate = useInvalidateQuality(projectId);
  return useMutation({
    mutationFn: (input: QualityRuleInput) => createQualityRule(projectId, input).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useUpdateQualityRule(projectId: number) {
  const invalidate = useInvalidateQuality(projectId);
  return useMutation({
    mutationFn: ({ ruleId, input }: { ruleId: number; input: QualityRuleUpdate }) =>
      updateQualityRule(ruleId, input).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useDeleteQualityRule(projectId: number) {
  const invalidate = useInvalidateQuality(projectId);
  return useMutation({
    mutationFn: (ruleId: number) => deleteQualityRule(ruleId).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useRunQualityRule(projectId: number) {
  const invalidate = useInvalidateQuality(projectId);
  return useMutation({
    mutationFn: (ruleId: number) => runQualityRule(ruleId).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useRunDatasourceQualityChecks(projectId: number) {
  const invalidate = useInvalidateQuality(projectId);
  return useMutation({
    mutationFn: (datasourceId: number) => runDatasourceQualityChecks(datasourceId).then(unwrap),
    onSuccess: invalidate,
  });
}
