import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  bulkCreateApiEndpoints,
  createApiEndpoint,
  deleteApiEndpoint,
  discoverApiEndpoints,
  listApiEndpoints,
  tryApiEndpoint,
  updateApiEndpoint,
} from "@/lib/actions/apiEndpoints";
import type { ActionResult } from "@/lib/actions/datasources";
import type { ApiEndpointInput, EndpointProposal } from "@/types/datasource";

/** Server Actions return {ok:false,error} instead of throwing — unwrapped into
 * the throw TanStack Query expects (same helper as hooks/useCatalog.ts). */
async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

const endpointsKey = (datasourceId: number) => ["api-endpoints", datasourceId] as const;

export function useApiEndpoints(datasourceId: number, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: endpointsKey(datasourceId),
    queryFn: () => listApiEndpoints(datasourceId).then(unwrap),
    enabled: options?.enabled ?? true,
  });
}

function useInvalidateEndpoints(datasourceId: number) {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: endpointsKey(datasourceId) });
    // The introspection picker lists endpoints, not tables.
    queryClient.invalidateQueries({ queryKey: ["catalog-schema-preview", datasourceId] });
  };
}

export function useSaveApiEndpoint(datasourceId: number) {
  const invalidate = useInvalidateEndpoints(datasourceId);
  return useMutation({
    mutationFn: ({ id, input }: { id: number | null; input: Partial<ApiEndpointInput> }) =>
      (id === null ? createApiEndpoint(datasourceId, input) : updateApiEndpoint(id, input)).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useDeleteApiEndpoint(datasourceId: number) {
  const invalidate = useInvalidateEndpoints(datasourceId);
  return useMutation({
    mutationFn: (endpointId: number) => deleteApiEndpoint(endpointId).then(unwrap),
    onSuccess: invalidate,
  });
}

export function useDiscoverApiEndpoints(datasourceId: number) {
  return useMutation({
    mutationFn: (source: { url?: string } | FormData) => discoverApiEndpoints(datasourceId, source).then(unwrap),
  });
}

export function useTryApiEndpoint(datasourceId: number) {
  return useMutation({
    mutationFn: (input: Partial<ApiEndpointInput>) => tryApiEndpoint(datasourceId, input).then(unwrap),
  });
}

export function useBulkCreateApiEndpoints(datasourceId: number) {
  const invalidate = useInvalidateEndpoints(datasourceId);
  return useMutation({
    mutationFn: (proposals: EndpointProposal[]) => bulkCreateApiEndpoints(datasourceId, proposals).then(unwrap),
    onSuccess: invalidate,
  });
}
