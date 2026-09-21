"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { ProjectLineage, RoutineScanState, SourceRoutineDetail } from "@/types/lineage";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** KPI → source columns and final SQL query → source tables, for the whole
 * project. Catalog-only: the backend parses the SQL, it never runs it. */
export async function getProjectLineage(projectId: number): Promise<ActionResult<ProjectLineage>> {
  try {
    const lineage = await apiFetch<ProjectLineage>(`/api/v1/projects/${projectId}/lineage/`);
    return { ok: true, data: lineage };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load data lineage.") };
  }
}

/** One view/procedure/function with its full definition (sqldev `view`). */
export async function getSourceRoutine(routineId: number): Promise<ActionResult<SourceRoutineDetail>> {
  try {
    const routine = await apiFetch<SourceRoutineDetail>(`/api/v1/routines/${routineId}/`);
    return { ok: true, data: routine };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the definition.") };
  }
}

/** Queues a (re)read of a datasource's views, procedures and functions
 * (sqldev `run`). The definitions are read through the read-only path and
 * analysed; nothing is executed. */
export async function scanDatasourceRoutines(datasourceId: number): Promise<ActionResult<RoutineScanState>> {
  try {
    const scan = await apiFetch<RoutineScanState>(`/api/v1/datasources/${datasourceId}/routines/scan/`, {
      method: "POST",
    });
    return { ok: true, data: scan };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to start the scan.") };
  }
}
