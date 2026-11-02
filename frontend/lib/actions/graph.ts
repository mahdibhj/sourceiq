"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { GraphNodeKind, ProjectGraph } from "@/types/graph";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** The project's Knowledge Graph. Empty filters mean "everything". */
export async function getProjectGraph(
  projectId: number,
  filters: { datasourceIds?: number[]; kinds?: GraphNodeKind[] } = {}
): Promise<ActionResult<ProjectGraph>> {
  const params = new URLSearchParams();
  for (const id of filters.datasourceIds ?? []) params.append("datasource", String(id));
  if (filters.kinds && filters.kinds.length > 0) params.set("kinds", filters.kinds.join(","));
  const query = params.toString();
  try {
    const graph = await apiFetch<ProjectGraph>(`/api/v1/projects/${projectId}/graph/${query ? `?${query}` : ""}`);
    return { ok: true, data: graph };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the knowledge graph.") };
  }
}
