"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { LLMCallLog, LLMCallLogFilterOptions, LLMCallLogFilters, LLMProvider, LLMProviderConfig } from "@/types/llm";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listLLMConfigs(
  orgSlug: string,
  projectId: number
): Promise<ActionResult<LLMProviderConfig[]>> {
  try {
    const page = await apiFetch<Paginated<LLMProviderConfig>>(`/api/v1/projects/${projectId}/llm-configs/`);
    return { ok: true, data: page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load AI provider configs.") };
  }
}

export async function createLLMConfig(
  orgSlug: string,
  projectId: number,
  input: {
    provider: LLMProvider;
    api_key: string;
    default_model?: string;
    azure_endpoint?: string;
    azure_deployment?: string;
    azure_api_version?: string;
    is_active?: boolean;
  }
): Promise<ActionResult<LLMProviderConfig>> {
  try {
    const config = await apiFetch<LLMProviderConfig>(`/api/v1/projects/${projectId}/llm-configs/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: config };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save AI provider config.") };
  }
}

export async function updateLLMConfig(
  orgSlug: string,
  projectId: number,
  configId: number,
  input: {
    api_key?: string;
    default_model?: string;
    azure_endpoint?: string;
    azure_deployment?: string;
    azure_api_version?: string;
    is_active?: boolean;
  }
): Promise<ActionResult<LLMProviderConfig>> {
  try {
    const config = await apiFetch<LLMProviderConfig>(`/api/v1/llm-configs/${configId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: config };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update AI provider config.") };
  }
}

export async function deleteLLMConfig(
  orgSlug: string,
  projectId: number,
  configId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<void>(`/api/v1/llm-configs/${configId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to remove AI provider config.") };
  }
}

export async function listLLMLogs(
  projectId: number,
  filters: LLMCallLogFilters = {}
): Promise<ActionResult<Paginated<LLMCallLog>>> {
  try {
    const params = new URLSearchParams();
    if (filters.task_name) params.set("task_name", filters.task_name);
    if (filters.provider) params.set("provider", filters.provider);
    if (filters.status) params.set("status", filters.status);
    if (filters.triggered_by) params.set("triggered_by", String(filters.triggered_by));
    if (filters.date_from) params.set("date_from", filters.date_from);
    if (filters.date_to) params.set("date_to", filters.date_to);
    const qs = params.toString();
    const page = await apiFetch<Paginated<LLMCallLog>>(
      `/api/v1/projects/${projectId}/llm-logs/${qs ? `?${qs}` : ""}`
    );
    return { ok: true, data: page };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load AI usage logs.") };
  }
}

export async function listLLMLogFilterOptions(projectId: number): Promise<ActionResult<LLMCallLogFilterOptions>> {
  try {
    const options = await apiFetch<LLMCallLogFilterOptions>(
      `/api/v1/projects/${projectId}/llm-logs/filter-options/`
    );
    return { ok: true, data: options };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load AI log filter options.") };
  }
}
