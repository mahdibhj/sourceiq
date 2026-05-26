import { useQuery } from "@tanstack/react-query";
import { type ActionResult, getOrganization } from "@/lib/actions/organizations";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

export function useOrganization(slug: string | undefined) {
  return useQuery({
    queryKey: ["organization", slug],
    queryFn: () => getOrganization(slug as string).then(unwrap),
    enabled: slug !== undefined,
  });
}
