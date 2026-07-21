import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  addLineage,
  archiveKpi,
  createKpi,
  deleteDocument,
  deleteLineage,
  getDocument,
  getKpi,
  getLineageSuggestions,
  listDocuments,
  listKpiDomains,
  listKpis,
  resolveDuplicate,
  triggerExtractKpis,
  triggerExtractText,
  unarchiveKpi,
  updateKpi,
  uploadDocument,
} from "@/lib/actions/kpis";
import type { KpiStatus } from "@/types/kpis";

/** Server Actions return {ok:false,error} instead of throwing (avoids Next.js
 * redacting thrown-error messages in production) — this unwraps that into the
 * throw TanStack Query expects, without losing the message. */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useKpiDomains() {
  return useQuery({
    queryKey: ["kpi-domains"],
    queryFn: () => listKpiDomains().then(unwrap),
    staleTime: 5 * 60 * 1000, // near-static, seeded platform-wide list
  });
}

export function useDocuments(projectId: number, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["kpis-documents", projectId],
    queryFn: () => listDocuments(projectId).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useDocument(documentId: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["kpis-document", documentId],
    queryFn: () => getDocument(documentId).then(unwrap),
    enabled: options?.enabled ?? true,
  });
}

export function useUploadDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (formData: FormData) => uploadDocument(projectId, formData).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-documents", projectId] }),
  });
}

export function useDeleteDocument(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => deleteDocument(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-documents", projectId] }),
  });
}

export function useTriggerExtractText(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (documentId: number) => triggerExtractText(documentId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-documents", projectId] }),
  });
}

export function useTriggerExtractKpis(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ documentId, provider }: { documentId: number; provider?: string }) =>
      triggerExtractKpis(documentId, provider).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] }),
  });
}

export function useKpis(
  projectId: number,
  options?: { refetchInterval?: number | false; archived?: boolean }
) {
  const archived = options?.archived ?? false;
  return useQuery({
    queryKey: ["kpis-list", projectId, archived],
    queryFn: () => listKpis(projectId, { archived }).then(unwrap),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useCreateKpi(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { domain: number; name: string; description?: string; formula?: string; granularity?: string }) =>
      createKpi(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] }),
  });
}

export function useKpi(kpiId: number, options?: { enabled?: boolean; refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["kpis-detail", kpiId],
    queryFn: () => getKpi(kpiId).then(unwrap),
    enabled: options?.enabled ?? true,
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useUpdateKpi(kpiId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (
      input: Partial<{
        name: string;
        description: string;
        formula: string;
        granularity: string;
        domain: number;
        status: KpiStatus;
      }>
    ) => updateKpi(kpiId, input).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["kpis-detail", kpiId] });
      queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] });
    },
  });
}

export function useLineageSuggestions(kpiId: number) {
  return useMutation({
    mutationFn: (provider?: string) => getLineageSuggestions(kpiId, provider).then(unwrap),
  });
}

export function useAddLineage(kpiId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (rows: { ds_column: number; role: string; aggregation?: string }[]) =>
      addLineage(kpiId, rows).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["kpis-detail", kpiId] });
      queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] });
    },
  });
}

export function useDeleteLineage(kpiId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (lineageId: number) => deleteLineage(lineageId).then(unwrap),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["kpis-detail", kpiId] });
      queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] });
    },
  });
}

export function useResolveDuplicate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ kpiId, action }: { kpiId: number; action: "accept_new" | "merge" | "discard" }) =>
      resolveDuplicate(kpiId, action).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] }),
  });
}

export function useArchiveKpi(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (kpiId: number) => archiveKpi(kpiId).then(unwrap),
    onSuccess: (_data, kpiId) => {
      queryClient.invalidateQueries({ queryKey: ["kpis-detail", kpiId] });
      queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] });
    },
  });
}

export function useUnarchiveKpi(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (kpiId: number) => unarchiveKpi(kpiId).then(unwrap),
    onSuccess: (_data, kpiId) => {
      queryClient.invalidateQueries({ queryKey: ["kpis-detail", kpiId] });
      queryClient.invalidateQueries({ queryKey: ["kpis-list", projectId] });
    },
  });
}
