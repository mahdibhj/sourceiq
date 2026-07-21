"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  DocResource,
  DocResourceSummary,
  KpiDomain,
  KpiMetricLineage,
  LineageSuggestions,
  ProjectKpi,
  ProjectKpiSummary,
} from "@/types/kpis";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listKpiDomains(): Promise<ActionResult<KpiDomain[]>> {
  try {
    const domains = await apiFetch<KpiDomain[]>("/api/v1/kpi-domains/");
    return { ok: true, data: domains };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load KPI domains.") };
  }
}

export async function listDocuments(projectId: number): Promise<ActionResult<DocResourceSummary[]>> {
  try {
    const documents = await apiFetch<DocResourceSummary[]>(`/api/v1/projects/${projectId}/documents/`);
    return { ok: true, data: documents };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load documents.") };
  }
}

export async function getDocument(documentId: number): Promise<ActionResult<DocResource>> {
  try {
    const document = await apiFetch<DocResource>(`/api/v1/documents/${documentId}/`);
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load document.") };
  }
}

export async function uploadDocument(projectId: number, formData: FormData): Promise<ActionResult<DocResource>> {
  try {
    const document = await apiFetch<DocResource>(`/api/v1/projects/${projectId}/documents/`, {
      method: "POST",
      body: formData,
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to upload document.") };
  }
}

export async function deleteDocument(documentId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/documents/${documentId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete document.") };
  }
}

export async function triggerExtractText(documentId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/documents/${documentId}/extract-text/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger text extraction.") };
  }
}

export async function triggerExtractKpis(
  documentId: number,
  provider?: string
): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/documents/${documentId}/extract-kpis/`, {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger KPI extraction.") };
  }
}

export async function listKpis(
  projectId: number,
  options?: { archived?: boolean }
): Promise<ActionResult<ProjectKpiSummary[]>> {
  try {
    const qs = options?.archived ? "?archived=true" : "";
    const kpis = await apiFetch<ProjectKpiSummary[]>(`/api/v1/projects/${projectId}/kpis/${qs}`);
    return { ok: true, data: kpis };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load KPIs.") };
  }
}

export async function createKpi(
  projectId: number,
  input: { domain: number; name: string; description?: string; formula?: string; granularity?: string }
): Promise<ActionResult<ProjectKpi>> {
  try {
    const kpi = await apiFetch<ProjectKpi>(`/api/v1/projects/${projectId}/kpis/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: kpi };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create KPI.") };
  }
}

export async function getKpi(kpiId: number): Promise<ActionResult<ProjectKpi>> {
  try {
    const kpi = await apiFetch<ProjectKpi>(`/api/v1/kpis/${kpiId}/`);
    return { ok: true, data: kpi };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load KPI.") };
  }
}

export async function updateKpi(kpiId: number, input: Partial<ProjectKpi>): Promise<ActionResult<ProjectKpi>> {
  try {
    const kpi = await apiFetch<ProjectKpi>(`/api/v1/kpis/${kpiId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: kpi };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update KPI.") };
  }
}

export async function getLineageSuggestions(
  kpiId: number,
  provider?: string
): Promise<ActionResult<LineageSuggestions>> {
  try {
    const query = provider ? `?provider=${encodeURIComponent(provider)}` : "";
    const result = await apiFetch<LineageSuggestions>(`/api/v1/kpis/${kpiId}/lineage-suggestions/${query}`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to get lineage suggestions.") };
  }
}

export async function addLineage(
  kpiId: number,
  rows: { ds_column: number; role: string; aggregation?: string }[]
): Promise<ActionResult<{ created: KpiMetricLineage[]; errors: unknown[] }>> {
  try {
    const result = await apiFetch<{ created: KpiMetricLineage[]; errors: unknown[] }>(
      `/api/v1/kpis/${kpiId}/lineage/`,
      { method: "POST", body: JSON.stringify(rows) }
    );
    revalidatePath("/orgs", "layout");
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to add lineage.") };
  }
}

export async function deleteLineage(lineageId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/lineage/${lineageId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to remove lineage.") };
  }
}

export async function resolveDuplicate(
  kpiId: number,
  action: "accept_new" | "merge" | "discard"
): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/kpis/${kpiId}/resolve-duplicate/`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to resolve duplicate.") };
  }
}

export async function archiveKpi(kpiId: number): Promise<ActionResult<ProjectKpi>> {
  try {
    const kpi = await apiFetch<ProjectKpi>(`/api/v1/kpis/${kpiId}/archive/`, { method: "POST" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: kpi };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to archive KPI.") };
  }
}

export async function unarchiveKpi(kpiId: number): Promise<ActionResult<ProjectKpi>> {
  try {
    const kpi = await apiFetch<ProjectKpi>(`/api/v1/kpis/${kpiId}/unarchive/`, { method: "POST" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: kpi };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to unarchive KPI.") };
  }
}
