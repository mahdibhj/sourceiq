"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { ProjectRelation, ProjectRelationFilters } from "@/types/relationships";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** Every detected or declared relation of the project, across its
 * datasources. Unpaginated — the backend returns a plain array. Validating a
 * relation reuses `updateRelation` (`lib/actions/catalog.ts`). */
export async function listProjectRelations(
  projectId: number,
  filters: ProjectRelationFilters = {}
): Promise<ActionResult<ProjectRelation[]>> {
  const params = new URLSearchParams();
  if (filters.datasourceId) params.set("datasource", String(filters.datasourceId));
  if (filters.review === "validated") params.set("validated", "true");
  if (filters.review === "to_review") params.set("validated", "false");
  if (filters.source) params.set("source", filters.source);
  const query = params.toString();
  try {
    const relations = await apiFetch<ProjectRelation[]>(
      `/api/v1/projects/${projectId}/relations/${query ? `?${query}` : ""}`
    );
    return { ok: true, data: relations };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load relationships.") };
  }
}
