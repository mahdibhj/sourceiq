import { useQuery } from "@tanstack/react-query";
import {
  type ActionResult,
  getAccessReview,
  getAuditLog,
  getAuthzCatalog,
  getInheritedAccess,
  getRecommendedPlan,
  getOrganizationPermissions,
  getProjectPermissions,
  listOrganizationRoleProfiles,
  listProjectRoleProfiles,
} from "@/lib/actions/authz";
import { type AuthzAction, type AuthzModule, type PermissionGrid, can } from "@/types/authz";

async function unwrap<T>(result: ActionResult<T>): Promise<T> {
  if (!result.ok) throw new Error(result.error);
  return result.data;
}

/**
 * The one accessor a component should reach for. `can("kpis", "edit")` — never
 * a role comparison, never a re-implementation of the matrix.
 *
 * While the grid is loading, `can` answers false: showing an action and then
 * withdrawing it is worse than showing it a beat late, and every write is
 * refused server-side anyway.
 */
function toChecker(grid: PermissionGrid | undefined) {
  return (module: AuthzModule, action: AuthzAction = "view") => can(grid, module, action);
}

export function useProjectPermissions(projectId: number | undefined) {
  const query = useQuery({
    queryKey: ["project-permissions", projectId],
    queryFn: () => getProjectPermissions(projectId as number).then(unwrap),
    enabled: projectId !== undefined,
  });
  return { ...query, can: toChecker(query.data?.modules), source: query.data?.source };
}

export function useOrganizationPermissions(orgSlug: string | undefined) {
  const query = useQuery({
    queryKey: ["organization-permissions", orgSlug],
    queryFn: () => getOrganizationPermissions(orgSlug as string).then(unwrap),
    enabled: orgSlug !== undefined,
  });
  return { ...query, can: toChecker(query.data?.modules), source: query.data?.source };
}

/**
 * For a component that already has the grid from its server parent — the
 * project shell passes `project.my_permissions` down rather than making every
 * screen fetch it again.
 */
export function usePermissionsFrom(grid: PermissionGrid | undefined) {
  return { can: toChecker(grid) };
}

export function useAuthzCatalog() {
  return useQuery({
    queryKey: ["authz-catalog"],
    queryFn: () => getAuthzCatalog().then(unwrap),
    // The module list changes with a backend release, not with user actions.
    staleTime: Infinity,
  });
}

export function useOrganizationRoleProfiles(orgSlug: string | undefined) {
  return useQuery({
    queryKey: ["role-profiles", "organization", orgSlug],
    queryFn: () => listOrganizationRoleProfiles(orgSlug as string).then(unwrap),
    enabled: orgSlug !== undefined,
  });
}

export function useProjectRoleProfiles(projectId: number | undefined) {
  return useQuery({
    queryKey: ["role-profiles", "project", projectId],
    queryFn: () => listProjectRoleProfiles(projectId as number).then(unwrap),
    enabled: projectId !== undefined,
  });
}

// --- P3 -------------------------------------------------------------------

export function useRecommendedPlan(orgSlug: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["recommended-plan", orgSlug],
    queryFn: () => getRecommendedPlan(orgSlug as string).then(unwrap),
    enabled: orgSlug !== undefined && enabled,
  });
}

export function useInheritedAccess(orgSlug: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["inherited-access", orgSlug],
    queryFn: () => getInheritedAccess(orgSlug as string).then(unwrap),
    enabled: orgSlug !== undefined && enabled,
  });
}

export function useAuditLog(
  orgSlug: string | undefined,
  filters: { event?: string; actor?: string } = {}
) {
  return useQuery({
    // The filters are part of the key: the backend does the filtering, so a
    // changed filter is a different query, not a client-side slice.
    queryKey: ["audit-log", orgSlug, filters.event ?? "", filters.actor ?? ""],
    queryFn: () => getAuditLog(orgSlug as string, filters).then(unwrap),
    enabled: orgSlug !== undefined,
  });
}

export function useAccessReview(orgSlug: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["access-review", orgSlug],
    queryFn: () => getAccessReview(orgSlug as string).then(unwrap),
    enabled: orgSlug !== undefined && enabled,
  });
}
