"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { UiOrder } from "@/types/uiOrder";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/**
 * Generic per-(user, project) drag-reorder store. `scope` is an opaque
 * namespaced key chosen by the calling feature (e.g. "kpi_domains",
 * `kpi_lines:${domainId}`) — this action never interprets it, so any screen
 * can reuse it with its own scope strings.
 */
export async function getUiOrder(projectId: number, scope: string): Promise<ActionResult<UiOrder>> {
  try {
    const order = await apiFetch<UiOrder>(`/api/v1/projects/${projectId}/ui-order/${encodeURIComponent(scope)}/`);
    return { ok: true, data: order };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load saved order.") };
  }
}

export async function saveUiOrder(
  projectId: number,
  scope: string,
  order: string[]
): Promise<ActionResult<UiOrder>> {
  try {
    const saved = await apiFetch<UiOrder>(`/api/v1/projects/${projectId}/ui-order/${encodeURIComponent(scope)}/`, {
      method: "PUT",
      body: JSON.stringify({ order }),
    });
    return { ok: true, data: saved };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save order.") };
  }
}
