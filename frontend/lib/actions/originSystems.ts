"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { OriginSystem, OriginSystemMatch, OriginSystemTable } from "@/types/originSystems";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listOriginSystems(): Promise<ActionResult<OriginSystem[]>> {
  try {
    const systems = await apiFetch<OriginSystem[]>("/api/v1/origin-systems/");
    return { ok: true, data: systems };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load origin systems.") };
  }
}

export type CaptureSource = {
  id: number;
  name: string;
  db_type: string;
  project: string;
  organization: string;
  table_count: number;
  documented_table_count: number;
};

/** Datasources that actually have an introspected catalogue, for the capture
 * picker — richest first. Super users only; the endpoint enforces it. */
export async function listCaptureSources(): Promise<ActionResult<CaptureSource[]>> {
  try {
    const sources = await apiFetch<CaptureSource[]>("/api/v1/origin-systems/capture-sources/");
    return { ok: true, data: sources };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load datasources.") };
  }
}

export async function listOriginSystemTables(
  originSystemId: number
): Promise<ActionResult<OriginSystemTable[]>> {
  try {
    const page = await apiFetch<{ results: OriginSystemTable[] } | OriginSystemTable[]>(
      `/api/v1/origin-systems/${originSystemId}/tables/`
    );
    return { ok: true, data: Array.isArray(page) ? page : page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the reference's tables.") };
  }
}

/** Create/update carry a logo file, so both go over multipart — same shape as
 * the KPI document upload. */
export async function saveOriginSystem(
  formData: FormData,
  originSystemId?: number
): Promise<ActionResult<OriginSystem>> {
  try {
    const system = await apiFetch<OriginSystem>(
      originSystemId ? `/api/v1/origin-systems/${originSystemId}/` : "/api/v1/origin-systems/",
      { method: originSystemId ? "PATCH" : "POST", body: formData }
    );
    return { ok: true, data: system };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save the origin system.") };
  }
}

export async function deleteOriginSystem(originSystemId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch(`/api/v1/origin-systems/${originSystemId}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the origin system.") };
  }
}

/** (Re)capture the reference's content from a datasource's catalogue. */
export async function captureOriginSystem(
  originSystemId: number,
  datasourceId: number
): Promise<ActionResult<OriginSystem>> {
  try {
    const system = await apiFetch<OriginSystem>(`/api/v1/origin-systems/${originSystemId}/capture/`, {
      method: "POST",
      body: JSON.stringify({ datasource: datasourceId }),
    });
    return { ok: true, data: system };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to capture the origin system.") };
  }
}

/** Dry run — what would match, and whether the choice looks wrong. Writes nothing. */
export async function previewOriginSystemMatch(
  datasourceId: number,
  originSystemId: number
): Promise<ActionResult<OriginSystemMatch>> {
  try {
    const report = await apiFetch<OriginSystemMatch>(
      `/api/v1/datasources/${datasourceId}/origin-system-match/?origin_system=${originSystemId}`
    );
    return { ok: true, data: report };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to compare with the origin system.") };
  }
}

export async function assignOriginSystem(
  datasourceId: number,
  originSystemId: number
): Promise<ActionResult<OriginSystemMatch>> {
  try {
    const report = await apiFetch<OriginSystemMatch>(`/api/v1/datasources/${datasourceId}/origin-system/`, {
      method: "POST",
      body: JSON.stringify({ origin_system: originSystemId }),
    });
    return { ok: true, data: report };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to import the documentation.") };
  }
}

export async function unassignOriginSystem(datasourceId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch(`/api/v1/datasources/${datasourceId}/origin-system/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to remove the origin system.") };
  }
}
