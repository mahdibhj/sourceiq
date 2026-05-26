/**
 * Merges a saved drag-reorder preference with the current live set of ids.
 * Ids no longer present (archived/deleted/reassigned elsewhere) are dropped
 * silently; ids not yet in the saved order (newly created, or never
 * reordered) are appended at the end in their given order. Pure and
 * side-effect free so staleness is handled entirely client-side — the
 * backend store never needs to know what these ids mean.
 */
export function mergeOrder(storedOrder: string[], liveIds: string[]): string[] {
  const liveSet = new Set(liveIds);
  const kept = storedOrder.filter((id) => liveSet.has(id));
  const keptSet = new Set(kept);
  const appended = liveIds.filter((id) => !keptSet.has(id));
  return [...kept, ...appended];
}
