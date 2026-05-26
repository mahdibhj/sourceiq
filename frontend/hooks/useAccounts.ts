import { useQuery } from "@tanstack/react-query";
import { type ActionResult, getCurrentUser } from "@/lib/actions/accounts";
import type { CurrentUser } from "@/types/account";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

// The logged-in user's own account info — first
// need: gating Agents Studio's "Legacy" status option to a superuser. Rarely
// changes mid-session, so a long staleTime avoids re-fetching it on every
// component that needs to know is_superuser.
export function useCurrentUser() {
  return useQuery<CurrentUser>({
    queryKey: ["current-user"],
    queryFn: () => getCurrentUser().then(unwrap),
    staleTime: 5 * 60 * 1000,
  });
}
