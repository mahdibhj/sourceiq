import { useQuery } from "@tanstack/react-query";
import { type ActionResult, getDashboardBreakdown, getProject } from "@/lib/actions/projects";
import type { DashboardTile, TokenDimension } from "@/types/project";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useProject(projectId: number | undefined) {
  return useQuery({
    queryKey: ["project", projectId],
    queryFn: () => getProject(projectId as number).then(unwrap),
    enabled: projectId !== undefined,
  });
}

/** `dimension` only applies to (and is only sent for) the "tokens" tile —
 * every other tile has one fixed breakdown. */
export function useDashboardBreakdown(projectId: number, tile: DashboardTile | null, dimension?: TokenDimension) {
  return useQuery({
    queryKey: ["dashboard-breakdown", projectId, tile, dimension],
    queryFn: () => getDashboardBreakdown(projectId, tile as DashboardTile, dimension).then(unwrap),
    enabled: tile !== null,
  });
}
