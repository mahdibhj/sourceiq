import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  archiveDocument,
  deleteDocument,
  buildDocument,
  createDocument,
  createSection,
  deleteSection,
  duplicateDocument,
  getDocument,
  getDocumentPreview,
  getDocumentationCoverage,
  listDocTemplates,
  listDocThemes,
  listDocuments,
  listExports,
  listScopeDatasources,
  listScopeDomains,
  reorderSections,
  requestExport,
  updateDocument,
  updateSection,
} from "@/lib/actions/documentation";
import type {
  CreateDocumentInput,
  CreateSectionInput,
  DocExportFormat,
  UpdateDocumentInput,
  UpdateSectionInput,
} from "@/types/documentation";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useDocuments(projectId: number) {
  return useQuery({
    queryKey: ["documents", projectId],
    queryFn: () => listDocuments(projectId).then(unwrap),
  });
}

export function useDocTemplates(projectId: number) {
  return useQuery({
    queryKey: ["doc-templates", projectId],
    queryFn: () => listDocTemplates(projectId).then(unwrap),
  });
}

export function useDocThemes(projectId: number) {
  return useQuery({
    queryKey: ["doc-themes", projectId],
    queryFn: () => listDocThemes(projectId).then(unwrap),
  });
}

export function useCreateDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: CreateDocumentInput) => createDocument(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["documents", projectId] }),
  });
}

export function useUpdateDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ documentId, input }: { documentId: number; input: UpdateDocumentInput }) =>
      updateDocument(documentId, input).then(unwrap),
    onSuccess: (_data, { documentId }) => {
      queryClient.invalidateQueries({ queryKey: ["documents", projectId] });
      // A document-level change (language, theme, title) alters what the
      // editor's live preview renders, not just the list row.
      queryClient.invalidateQueries({ queryKey: ["document", documentId] });
      queryClient.invalidateQueries({ queryKey: ["doc-preview", documentId] });
    },
  });
}

export function useDeleteDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => deleteDocument(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["documents", projectId] }),
  });
}

export function useArchiveDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => archiveDocument(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["documents", projectId] }),
  });
}

export function useDuplicateDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => duplicateDocument(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["documents", projectId] }),
  });
}

export function useDocument(documentId: number) {
  return useQuery({
    queryKey: ["document", documentId],
    queryFn: () => getDocument(documentId).then(unwrap),
  });
}

export function useDocumentPreview(documentId: number, live = true) {
  return useQuery({
    queryKey: ["doc-preview", documentId, live],
    queryFn: () => getDocumentPreview(documentId, live).then(unwrap),
  });
}

export function useDocumentationCoverage(projectId: number) {
  return useQuery({
    queryKey: ["documentation-coverage", projectId],
    queryFn: () => getDocumentationCoverage(projectId).then(unwrap),
  });
}

export function useBuildDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => buildDocument(documentId).then(unwrap),
    onSuccess: (document) => {
      queryClient.invalidateQueries({ queryKey: ["documents", projectId] });
      queryClient.invalidateQueries({ queryKey: ["document", document.id] });
      queryClient.invalidateQueries({ queryKey: ["doc-preview", document.id] });
    },
  });
}

// --- Sections ---

function useSectionMutation<TArgs, TResult>(documentId: number, fn: (args: TArgs) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["document", documentId] });
      queryClient.invalidateQueries({ queryKey: ["doc-preview", documentId] });
    },
  });
}

export function useCreateSection(documentId: number) {
  return useSectionMutation(documentId, (input: CreateSectionInput) =>
    createSection(documentId, input).then(unwrap)
  );
}

export function useUpdateSection(documentId: number) {
  return useSectionMutation(documentId, ({ sectionId, input }: { sectionId: number; input: UpdateSectionInput }) =>
    updateSection(sectionId, input).then(unwrap)
  );
}

export function useDeleteSection(documentId: number) {
  return useSectionMutation(documentId, (sectionId: number) => deleteSection(sectionId).then(unwrap));
}

export function useReorderSections(documentId: number) {
  return useSectionMutation(documentId, (order: number[]) => reorderSections(documentId, order).then(unwrap));
}

export function useScopeDatasources(projectId: number) {
  return useQuery({
    queryKey: ["scope-datasources", projectId],
    queryFn: () => listScopeDatasources(projectId).then(unwrap),
  });
}

export function useScopeDomains() {
  return useQuery({
    queryKey: ["scope-domains"],
    queryFn: () => listScopeDomains().then(unwrap),
  });
}

// --- Exports ---

export function useExports(documentId: number) {
  return useQuery({
    queryKey: ["doc-exports", documentId],
    queryFn: () => listExports(documentId).then(unwrap),
    // Poll while any export is still rendering (Celery), same as
    // DocResource.extraction_status.
    refetchInterval: (query) =>
      (query.state.data ?? []).some((e) => e.status === "pending") ? 2000 : false,
  });
}

export function useRequestExport(documentId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (format: DocExportFormat) => requestExport(documentId, format).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["doc-exports", documentId] }),
  });
}
