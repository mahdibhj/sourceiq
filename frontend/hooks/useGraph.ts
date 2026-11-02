import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type ActionResult, getProjectGraph } from "@/lib/actions/graph";
import type { GraphNodeKind } from "@/types/graph";

/** Server Actions return {ok:false,error} instead of throwing — this unwraps
 * that into the throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProjectGraph(projectId: number, datasourceIds: number[], kinds: GraphNodeKind[]) {
  const datasourceKey = [...datasourceIds].sort((a, b) => a - b);
  const kindKey = [...kinds].sort();
  return useQuery({
    queryKey: ["project-graph", projectId, datasourceKey, kindKey],
    queryFn: () => getProjectGraph(projectId, { datasourceIds: datasourceKey, kinds: kindKey }).then(unwrap),
    // Keep the last graph on screen while a filter change refetches, instead
    // of flashing an empty canvas.
    placeholderData: keepPreviousData,
  });
}
