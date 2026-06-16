"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { ApiEndpoint, ApiEndpointInput, DiscoveryResult, EndpointProposal, TryResult } from "@/types/datasource";
import type { ActionResult } from "./datasources";

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

// An API datasource's endpoints and their discovery (API_DATASOURCES.md).
// Discover and Try call the client's API and change nothing; bulk-create
// saves the proposals the user kept.

export async function listApiEndpoints(datasourceId: number): Promise<ActionResult<ApiEndpoint[]>> {
  try {
    const endpoints = await apiFetch<ApiEndpoint[]>(`/api/v1/datasources/${datasourceId}/endpoints/`);
    return { ok: true, data: endpoints };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load endpoints.") };
  }
}

export async function createApiEndpoint(
  datasourceId: number,
  input: Partial<ApiEndpointInput>
): Promise<ActionResult<ApiEndpoint>> {
  try {
    const endpoint = await apiFetch<ApiEndpoint>(`/api/v1/datasources/${datasourceId}/endpoints/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: endpoint };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create endpoint.") };
  }
}

export async function updateApiEndpoint(
  endpointId: number,
  input: Partial<ApiEndpointInput>
): Promise<ActionResult<ApiEndpoint>> {
  try {
    const endpoint = await apiFetch<ApiEndpoint>(`/api/v1/api-endpoints/${endpointId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: endpoint };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update endpoint.") };
  }
}

export async function deleteApiEndpoint(endpointId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/api-endpoints/${endpointId}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete endpoint.") };
  }
}

/** OData: from $metadata (send nothing). REST: an OpenAPI 3 document, by
 * `url` or as an uploaded `document` in the FormData. */
export async function discoverApiEndpoints(
  datasourceId: number,
  source: { url?: string } | FormData
): Promise<ActionResult<DiscoveryResult>> {
  try {
    const result = await apiFetch<DiscoveryResult>(`/api/v1/datasources/${datasourceId}/discover/`, {
      method: "POST",
      body: source instanceof FormData ? source : JSON.stringify(source),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Discovery failed.") };
  }
}

export async function tryApiEndpoint(
  datasourceId: number,
  input: Partial<ApiEndpointInput>
): Promise<ActionResult<TryResult>> {
  try {
    const result = await apiFetch<TryResult>(`/api/v1/datasources/${datasourceId}/endpoints/try/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to try this endpoint.") };
  }
}

export async function bulkCreateApiEndpoints(
  datasourceId: number,
  endpoints: EndpointProposal[]
): Promise<ActionResult<ApiEndpoint[]>> {
  try {
    const created = await apiFetch<ApiEndpoint[]>(`/api/v1/datasources/${datasourceId}/endpoints/bulk-create/`, {
      method: "POST",
      body: JSON.stringify({ endpoints }),
    });
    return { ok: true, data: created };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create the selected endpoints.") };
  }
}
