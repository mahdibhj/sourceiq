import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ActionResult, getUiOrder, saveUiOrder } from "@/lib/actions/uiOrder";
import type { UiOrder } from "@/types/uiOrder";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

/**
 * Generic per-(user, project) drag-reorder store. `scope` is an opaque key
 * owned entirely by the calling screen (e.g. "kpi_domains",
 * `kpi_lines:${domainId}`) — reusable by any future drag-reorderable list
 * without change.
 */
export function useUiOrder(projectId: number, scope: string) {
  return useQuery({
    queryKey: ["ui-order", projectId, scope],
    queryFn: () => getUiOrder(projectId, scope).then(unwrap),
  });
}

/**
 * Optimistic: the query cache is written synchronously in `onMutate`, before
 * the PUT resolves, so the caller's `order`/`items` prop reflects the drop
 * position immediately. Without this, dnd-kit's own drag-end reset (which
 * snaps the dragged element back to its pre-drag position the instant the
 * pointer is released) briefly shows the old order until the network
 * round-trip completes and the row/tab visibly jumps — a snap-back-then-jump
 * flicker on every drag. `onError` rolls the cache back to what it held
 * before the optimistic write if the save fails.
 */
export function useSaveUiOrder(projectId: number, scope: string) {
  const queryClient = useQueryClient();
  const queryKey = ["ui-order", projectId, scope];
  return useMutation({
    mutationFn: (order: string[]) => saveUiOrder(projectId, scope, order).then(unwrap),
    onMutate: async (order: string[]) => {
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData<UiOrder>(queryKey);
      queryClient.setQueryData<UiOrder>(queryKey, { scope, order });
      return { previous };
    },
    onError: (_err, _order, context) => {
      if (context?.previous) queryClient.setQueryData(queryKey, context.previous);
    },
    onSuccess: (data: UiOrder) => queryClient.setQueryData(queryKey, data),
  });
}
