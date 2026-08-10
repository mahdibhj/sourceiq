"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch, apiFetchBinaryBase64, apiFetchText } from "@/lib/api/client";
import type {
  CreateDocumentInput,
  CreateSectionInput,
  DocExportFormat,
  DocExportItem,
  DocSectionItem,
  DocTemplateListItem,
  DocThemeListItem,
  DocumentDetail,
  DocumentListItem,
  DocumentationCoverage,
  ScopeOption,
  UpdateDocumentInput,
  UpdateSectionInput,
} from "@/types/documentation";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listDocuments(projectId: number): Promise<ActionResult<DocumentListItem[]>> {
  try {
    const documents = await apiFetch<DocumentListItem[]>(`/api/v1/projects/${projectId}/doc-documents/`);
    return { ok: true, data: documents };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load documents.") };
  }
}

export async function listDocTemplates(projectId: number): Promise<ActionResult<DocTemplateListItem[]>> {
  try {
    const templates = await apiFetch<DocTemplateListItem[]>(`/api/v1/projects/${projectId}/doc-templates/`);
    return { ok: true, data: templates };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load templates.") };
  }
}

export async function listDocThemes(projectId: number): Promise<ActionResult<DocThemeListItem[]>> {
  try {
    const themes = await apiFetch<DocThemeListItem[]>(`/api/v1/projects/${projectId}/doc-themes/`);
    return { ok: true, data: themes };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load themes.") };
  }
}

export async function createDocument(
  projectId: number,
  input: CreateDocumentInput
): Promise<ActionResult<DocumentDetail>> {
  try {
    const document = await apiFetch<DocumentDetail>(`/api/v1/projects/${projectId}/doc-documents/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create document.") };
  }
}

export async function updateDocument(
  documentId: number,
  input: UpdateDocumentInput
): Promise<ActionResult<DocumentDetail>> {
  try {
    const document = await apiFetch<DocumentDetail>(`/api/v1/doc-documents/${documentId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update document.") };
  }
}

export async function archiveDocument(documentId: number): Promise<ActionResult<null>> {
  try {
    // Archiving is its own action — `DELETE` really deletes.
    await apiFetch<null>(`/api/v1/doc-documents/${documentId}/archive/`, { method: "POST" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to archive document.") };
  }
}

export async function deleteDocument(documentId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/doc-documents/${documentId}/`, { method: "DELETE" });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete document.") };
  }
}

export async function duplicateDocument(documentId: number): Promise<ActionResult<DocumentDetail>> {
  try {
    const document = await apiFetch<DocumentDetail>(`/api/v1/doc-documents/${documentId}/duplicate/`, {
      method: "POST",
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to duplicate document.") };
  }
}

export async function getDocument(documentId: number): Promise<ActionResult<DocumentDetail>> {
  try {
    const document = await apiFetch<DocumentDetail>(`/api/v1/doc-documents/${documentId}/`);
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load document.") };
  }
}

export async function buildDocument(documentId: number): Promise<ActionResult<DocumentDetail>> {
  try {
    const document = await apiFetch<DocumentDetail>(`/api/v1/doc-documents/${documentId}/build/`, {
      method: "POST",
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: document };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to build document.") };
  }
}

/** Raw HTML for the iframe preview (BFF: the browser can't reach the backend). */
export async function getDocumentPreview(documentId: number, live = true): Promise<ActionResult<string>> {
  try {
    const html = await apiFetchText(`/api/v1/doc-documents/${documentId}/preview/${live ? "?live=1" : ""}`);
    return { ok: true, data: html };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load preview.") };
  }
}

export async function getDocumentationCoverage(
  projectId: number
): Promise<ActionResult<DocumentationCoverage>> {
  try {
    const coverage = await apiFetch<DocumentationCoverage>(
      `/api/v1/projects/${projectId}/documentation-coverage/`
    );
    return { ok: true, data: coverage };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load coverage.") };
  }
}

// --- Sections (editor) ---

export async function createSection(
  documentId: number,
  input: CreateSectionInput
): Promise<ActionResult<DocSectionItem>> {
  try {
    const section = await apiFetch<DocSectionItem>(`/api/v1/doc-documents/${documentId}/sections/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: section };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to add section.") };
  }
}

export async function updateSection(
  sectionId: number,
  input: UpdateSectionInput
): Promise<ActionResult<DocSectionItem>> {
  try {
    const section = await apiFetch<DocSectionItem>(`/api/v1/doc-sections/${sectionId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: section };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update section.") };
  }
}

export async function deleteSection(sectionId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/doc-sections/${sectionId}/`, { method: "DELETE" });
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete section.") };
  }
}

export async function reorderSections(
  documentId: number,
  order: number[]
): Promise<ActionResult<DocSectionItem[]>> {
  try {
    const sections = await apiFetch<DocSectionItem[]>(
      `/api/v1/doc-documents/${documentId}/sections/order/`,
      { method: "PUT", body: JSON.stringify({ order }) }
    );
    return { ok: true, data: sections };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to reorder sections.") };
  }
}

// --- Scope pickers ---

export async function listScopeDatasources(projectId: number): Promise<ActionResult<ScopeOption[]>> {
  try {
    const datasources = await apiFetch<{ id: number; name: string }[]>(
      `/api/v1/projects/${projectId}/datasources/`
    );
    return { ok: true, data: datasources.map((d) => ({ id: d.id, name: d.name })) };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load data sources.") };
  }
}

export async function listScopeDomains(): Promise<ActionResult<ScopeOption[]>> {
  try {
    const domains = await apiFetch<{ id: number; name: string }[]>(`/api/v1/kpi-domains/`);
    return { ok: true, data: domains.map((d) => ({ id: d.id, name: d.name })) };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load KPI domains.") };
  }
}

// --- Exports ---

export async function listExports(documentId: number): Promise<ActionResult<DocExportItem[]>> {
  try {
    const exports = await apiFetch<DocExportItem[]>(`/api/v1/doc-documents/${documentId}/exports/`);
    return { ok: true, data: exports };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load exports.") };
  }
}

export async function requestExport(
  documentId: number,
  format: DocExportFormat
): Promise<ActionResult<DocExportItem>> {
  try {
    const export_ = await apiFetch<DocExportItem>(`/api/v1/doc-documents/${documentId}/exports/`, {
      method: "POST",
      body: JSON.stringify({ format }),
    });
    return { ok: true, data: export_ };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to start export.") };
  }
}

export async function downloadExport(
  exportId: number
): Promise<ActionResult<{ base64: string; contentType: string }>> {
  try {
    const file = await apiFetchBinaryBase64(`/api/v1/doc-exports/${exportId}/download/`);
    return { ok: true, data: file };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to download export.") };
  }
}
