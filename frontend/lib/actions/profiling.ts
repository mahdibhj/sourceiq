"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { ProjectProfiling } from "@/types/profiling";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** Project-wide profiling coverage. Running profiling reuses the catalog
 * actions (`triggerProfile`, `triggerProfileAll` in `lib/actions/catalog.ts`). */
export async function getProjectProfiling(
  projectId: number,
  datasourceIds: number[] = []
): Promise<ActionResult<ProjectProfiling>> {
  const params = new URLSearchParams();
  for (const id of datasourceIds) params.append("datasource", String(id));
  const query = params.toString();
  try {
    const profiling = await apiFetch<ProjectProfiling>(
      `/api/v1/projects/${projectId}/profiling/${query ? `?${query}` : ""}`
    );
    return { ok: true, data: profiling };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load profiling.") };
  }
}
