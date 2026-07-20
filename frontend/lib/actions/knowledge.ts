"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { DocInsight, DsDocument, DsDocumentSummary } from "@/types/knowledge";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listDocuments(datasourceId: number): Promise<ActionResult<DsDocumentSummary[]>> {
  try {
    const documents = await apiFetch<DsDocumentSummary[]>(`/api/v1/datasources/${datasourceId}/documents/`);
    return { ok: true, data: documents };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load documents.") };
  }
}

export async function getDocument(documentId: number): Promise<ActionResult<DsDocument>> {
  try {
    const document = await apiFetch<DsDocument>(`/api/v1/ds-documents/${documentId}/`);
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load document.") };
  }
}

export async function uploadDocument(
  datasourceId: number,
  formData: FormData,
): Promise<ActionResult<DsDocument>> {
  try {
    const document = await apiFetch<DsDocument>(`/api/v1/datasources/${datasourceId}/documents/`, {
      method: "POST",
      body: formData,
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to upload document.") };
  }
}

export async function addDocumentFromUrl(
  datasourceId: number,
  url: string,
  title?: string,
): Promise<ActionResult<DsDocument>> {
  try {
    const document = await apiFetch<DsDocument>(`/api/v1/datasources/${datasourceId}/documents/from-url/`, {
      method: "POST",
      body: JSON.stringify({ url, title }),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to read this URL.") };
  }
}

export async function addDocumentFromText(
  datasourceId: number,
  title: string,
  text: string,
): Promise<ActionResult<DsDocument>> {
  try {
    const document = await apiFetch<DsDocument>(`/api/v1/datasources/${datasourceId}/documents/from-text/`, {
      method: "POST",
      body: JSON.stringify({ title, text }),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save this text.") };
  }
}

export async function reanalyzeDocument(
  documentId: number,
  options?: { refetch?: boolean },
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/ds-documents/${documentId}/reanalyze/`, {
      method: "POST",
      body: JSON.stringify({ refetch: options?.refetch ?? false }),
    });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to queue re-analysis.") };
  }
}

export async function deleteDocument(documentId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/ds-documents/${documentId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete document.") };
  }
}

export async function listDocumentInsights(documentId: number): Promise<ActionResult<DocInsight[]>> {
  try {
    const insights = await apiFetch<DocInsight[]>(`/api/v1/ds-documents/${documentId}/insights/`);
    return { ok: true, data: insights };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load insights.") };
  }
}

export async function listTableInsights(tableId: number): Promise<ActionResult<DocInsight[]>> {
  try {
    const insights = await apiFetch<DocInsight[]>(`/api/v1/tables/${tableId}/doc-insights/`);
    return { ok: true, data: insights };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load insights.") };
  }
}

export async function updateInsight(
  insightId: number,
  input: Partial<Pick<DocInsight, "status" | "statement" | "kind" | "usage_tags">>,
): Promise<ActionResult<DocInsight>> {
  try {
    const insight = await apiFetch<DocInsight>(`/api/v1/doc-insights/${insightId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: insight };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update insight.") };
  }
}
