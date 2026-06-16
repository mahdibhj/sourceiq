"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { ApiConnectionInput, DataSource, LlmDataExposure } from "@/types/datasource";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

// A database sends the SQL connection fields; an API sends `api_connection`
// and leaves them out — the backend refuses the other kind's fields
// (API_DATASOURCES.md).
type DataSourceInput = {
  name: string;
  db_type_id: number;
  host?: string;
  port?: number;
  database_name?: string;
  schema_name?: string;
  username?: string;
  password?: string;
  api_connection?: Partial<ApiConnectionInput>;
  llm_data_exposure?: LlmDataExposure;
};

export async function createDataSource(
  orgSlug: string,
  projectId: number,
  input: DataSourceInput
): Promise<ActionResult<DataSource>> {
  try {
    const datasource = await apiFetch<DataSource>(`/api/v1/projects/${projectId}/datasources/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/datasources`);
    return { ok: true, data: datasource };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create datasource.") };
  }
}

export async function updateDataSource(
  orgSlug: string,
  projectId: number,
  datasourceId: number,
  input: Partial<DataSourceInput>
): Promise<ActionResult<DataSource>> {
  try {
    const datasource = await apiFetch<DataSource>(`/api/v1/datasources/${datasourceId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/datasources`);
    return { ok: true, data: datasource };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update datasource.") };
  }
}

export async function deleteDataSource(
  orgSlug: string,
  projectId: number,
  datasourceId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/datasources/${datasourceId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/datasources`);
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete datasource.") };
  }
}

export async function testConnectionFields(input: {
  // The datasource doesn't exist yet, so the project is what the backend
  // scopes the request to: only a management role on it may test a
  // connection, and only public hosts are reachable (C-04 of the security
  // review). Required.
  project: number;
  db_type_id: number;
  host?: string;
  port?: number;
  database_name?: string;
  username?: string;
  password?: string;
  api_connection?: ApiConnectionInput;
}): Promise<ActionResult<{ ok: boolean; message: string }>> {
  try {
    const result = await apiFetch<{ ok: boolean; message: string }>("/api/v1/datasources/test-connection/", {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to test connection.") };
  }
}

export async function testDataSourceConnection(
  orgSlug: string,
  projectId: number,
  datasourceId: number
): Promise<ActionResult<{ ok: boolean; message: string; datasource: DataSource }>> {
  try {
    const result = await apiFetch<{ ok: boolean; message: string; datasource: DataSource }>(
      `/api/v1/datasources/${datasourceId}/test-connection/`,
      { method: "POST" }
    );
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/datasources`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to test connection.") };
  }
}
