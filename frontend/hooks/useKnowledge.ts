import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  addDocumentFromText,
  addDocumentFromUrl,
  deleteDocument,
  listDocumentInsights,
  listDocuments,
  listTableInsights,
  reanalyzeDocument,
  updateInsight,
  uploadDocument,
} from "@/lib/actions/knowledge";
import type { DocInsight } from "@/types/knowledge";

/** Server Actions return {ok:false,error} instead of throwing — same unwrap as
 * useCatalog, for the same reason (Next.js redacts thrown-error messages). */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export const documentsKey = (datasourceId: number) => ["ds-documents", datasourceId] as const;
export const documentInsightsKey = (documentId: number) => ["ds-document-insights", documentId] as const;
export const tableInsightsKey = (tableId: number) => ["table-doc-insights", tableId] as const;

export function useDocuments(datasourceId: number, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: documentsKey(datasourceId),
    queryFn: () => listDocuments(datasourceId).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useDocumentInsights(documentId: number | null) {
  return useQuery({
    queryKey: documentInsightsKey(documentId ?? 0),
    queryFn: () => listDocumentInsights(documentId as number).then(unwrap),
    enabled: documentId !== null,
  });
}

export function useTableInsights(tableId: number | null) {
  return useQuery({
    queryKey: tableInsightsKey(tableId ?? 0),
    queryFn: () => listTableInsights(tableId as number).then(unwrap),
    enabled: tableId !== null,
  });
}

export function useUploadDocument(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (formData: FormData) => uploadDocument(datasourceId, formData).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) }),
  });
}

export function useAddDocumentFromUrl(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { url: string; title?: string }) =>
      addDocumentFromUrl(datasourceId, input.url, input.title).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) }),
  });
}

export function useAddDocumentFromText(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { title: string; text: string }) =>
      addDocumentFromText(datasourceId, input.title, input.text).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) }),
  });
}

export function useReanalyzeDocument(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { documentId: number; refetch?: boolean }) =>
      reanalyzeDocument(input.documentId, { refetch: input.refetch }).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) }),
  });
}

export function useDeleteDocument(datasourceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => deleteDocument(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) }),
  });
}

export function useUpdateInsight(documentId: number, datasourceId?: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { insightId: number } & Partial<DocInsight>) => {
      const { insightId, ...rest } = input;
      return updateInsight(insightId, rest).then(unwrap);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: documentInsightsKey(documentId) });
      // The document list shows a "N to review" count that a review changes.
      if (datasourceId !== undefined) {
        queryClient.invalidateQueries({ queryKey: documentsKey(datasourceId) });
      }
    },
  });
}
