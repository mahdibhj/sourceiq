import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ActionResult,
  archiveQueryExec,
  chatQueryExec,
  createQueryExec,
  deleteQueryExec,
  finalizeQueryExec,
  getQueryExec,
  getQueryExecLineage,
  listQueryExecRelatedKnowledge,
  listQueryExecs,
  previewQueryExec,
  suggestQueryExecTables,
  unarchiveQueryExec,
  updateQueryExec,
} from "@/lib/actions/sqldev";
import type { QueryExec } from "@/types/sqldev";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useQueryExecs(projectId: number, options?: { archived?: boolean }) {
  const archived = options?.archived ?? false;
  return useQuery({
    queryKey: ["query-execs", projectId, archived],
    queryFn: () => listQueryExecs(projectId, { archived }).then(unwrap),
  });
}

export function useQueryExec(queryExecId: number | null, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: ["query-exec", queryExecId],
    queryFn: () => getQueryExec(queryExecId as number).then(unwrap),
    enabled: queryExecId !== null,
    refetchInterval: options?.refetchInterval ?? false,
  });
}

/** Scoped by the worksheet's `relevant_tables`, so it's keyed on them too —
 * adding or removing a table changes which documented rules apply, and the
 * rail has to follow rather than show a stale set. */
export function useQueryExecRelatedKnowledge(queryExecId: number | null, relevantTables: number[] | undefined) {
  return useQuery({
    queryKey: ["query-exec-related-knowledge", queryExecId, relevantTables],
    queryFn: () => listQueryExecRelatedKnowledge(queryExecId as number).then(unwrap),
    enabled: queryExecId !== null,
  });
}

/** Keyed under the query exec and on its `source_sql`, so saving new SQL
 * re-parses which source tables it reads instead of showing a stale list. */
export function useQueryExecLineage(queryExecId: number | null, sourceSql: string | undefined) {
  return useQuery({
    queryKey: ["query-exec", queryExecId, "lineage", sourceSql],
    queryFn: () => getQueryExecLineage(queryExecId as number).then(unwrap),
    enabled: queryExecId !== null && sourceSql !== undefined,
  });
}

export function useCreateQueryExec(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof createQueryExec>[1]) => createQueryExec(projectId, input).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] }),
  });
}

export function useUpdateQueryExec(queryExecId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof updateQueryExec>[1]) => updateQueryExec(queryExecId, input).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", queryExecId], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}

export function useDeleteQueryExec(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (queryExecId: number) => deleteQueryExec(queryExecId).then(unwrap),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] }),
  });
}

export function useChatQueryExec(queryExecId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (message?: string) => chatQueryExec(queryExecId, message).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", queryExecId], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}

export function useSuggestQueryExecTables(queryExecId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => suggestQueryExecTables(queryExecId).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", queryExecId], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}

export function usePreviewQueryExec(queryExecId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => previewQueryExec(queryExecId).then(unwrap),
    onSuccess: (data: QueryExec) => queryClient.setQueryData(["query-exec", queryExecId], data),
  });
}

export function useFinalizeQueryExec(queryExecId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => finalizeQueryExec(queryExecId).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", queryExecId], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}

export function useArchiveQueryExec(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (queryExecId: number) => archiveQueryExec(queryExecId).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}

export function useUnarchiveQueryExec(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (queryExecId: number) => unarchiveQueryExec(queryExecId).then(unwrap),
    onSuccess: (data: QueryExec) => {
      queryClient.setQueryData(["query-exec", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["query-execs", projectId] });
    },
  });
}
