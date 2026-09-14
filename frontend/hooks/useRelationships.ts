import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { updateRelation } from "@/lib/actions/catalog";
import { type ActionResult, listProjectRelations } from "@/lib/actions/relationships";
import type { ProjectRelationFilters } from "@/types/relationships";

/** Server Actions return {ok:false,error} instead of throwing (avoids Next.js
 * redacting thrown-error messages in production) — this unwraps that into the
 * throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProjectRelations(projectId: number, filters: ProjectRelationFilters = {}) {
  const datasourceId = filters.datasourceId ?? null;
  const review = filters.review ?? "all";
  const source = filters.source ?? null;
  return useQuery({
    queryKey: ["project-relations", projectId, datasourceId, review, source],
    queryFn: () => listProjectRelations(projectId, { datasourceId, review, source }).then(unwrap),
  });
}

/** Validate / unvalidate one relation — the existing `PATCH /relations/{id}/`
 * the Schema Explorer's Relations tab already uses. Refreshes this screen and
 * the per-table relation lists that may be cached for either side. */
export function useSetRelationValidated(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ relationId, isValidated }: { relationId: number; isValidated: boolean }) =>
      updateRelation(relationId, { is_validated: isValidated }).then(unwrap),
    onSuccess: (relation) => {
      queryClient.invalidateQueries({ queryKey: ["project-relations", projectId] });
      for (const tableId of [relation.from_table_id, relation.to_table_id]) {
        queryClient.invalidateQueries({ queryKey: ["catalog-relations", tableId] });
        queryClient.invalidateQueries({ queryKey: ["catalog-table", tableId] });
      }
    },
  });
}
