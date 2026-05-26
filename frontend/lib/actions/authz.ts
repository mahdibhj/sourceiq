"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  AccessReviewRow,
  AuditLogPage,
  AuthzCatalog,
  InheritedAccessEntry,
  MyPermissions,
  PermissionGrid,
  RecommendedPlan,
  RoleProfile,
} from "@/types/authz";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function getProjectPermissions(projectId: number): Promise<ActionResult<MyPermissions>> {
  try {
    return { ok: true, data: await apiFetch<MyPermissions>(`/api/v1/projects/${projectId}/my-permissions/`) };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load permissions.") };
  }
}

export async function getOrganizationPermissions(orgSlug: string): Promise<ActionResult<MyPermissions>> {
  try {
    return {
      ok: true,
      data: await apiFetch<MyPermissions>(`/api/v1/organizations/${orgSlug}/my-permissions/`),
    };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load permissions.") };
  }
}

export async function getAuthzCatalog(): Promise<ActionResult<AuthzCatalog>> {
  try {
    return { ok: true, data: await apiFetch<AuthzCatalog>("/api/v1/authz/catalog/") };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the module catalog.") };
  }
}

// --- role profiles -------------------------------------------------------
// Organization and project scopes share one shape; only the base path differs,
// which is why these take it rather than duplicating six functions.

function orgBase(orgSlug: string) {
  return `/api/v1/organizations/${orgSlug}/role-profiles/`;
}

function projectBase(projectId: number) {
  return `/api/v1/projects/${projectId}/role-profiles/`;
}

export async function listOrganizationRoleProfiles(orgSlug: string): Promise<ActionResult<RoleProfile[]>> {
  try {
    return { ok: true, data: await apiFetch<RoleProfile[]>(orgBase(orgSlug)) };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load roles.") };
  }
}

export async function listProjectRoleProfiles(projectId: number): Promise<ActionResult<RoleProfile[]>> {
  try {
    return { ok: true, data: await apiFetch<RoleProfile[]>(projectBase(projectId)) };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load roles.") };
  }
}

export async function duplicateOrganizationRoleProfile(
  orgSlug: string,
  input: { clone_from: number; code: string; name: string; description?: string }
): Promise<ActionResult<RoleProfile>> {
  try {
    const profile = await apiFetch<RoleProfile>(orgBase(orgSlug), {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: profile };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to duplicate the role.") };
  }
}

export async function updateOrganizationRoleProfile(
  orgSlug: string,
  profileId: number,
  input: Partial<{ name: string; description: string; grid: PermissionGrid; project_access: string }>
): Promise<ActionResult<RoleProfile>> {
  try {
    const profile = await apiFetch<RoleProfile>(`${orgBase(orgSlug)}${profileId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: profile };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save the role.") };
  }
}

export async function deleteOrganizationRoleProfile(
  orgSlug: string,
  profileId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`${orgBase(orgSlug)}${profileId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: null };
  } catch (error) {
    // The backend answers 409 `role_profile_in_use` with the count in the
    // message; surfacing it verbatim is more useful than a generic failure.
    return { ok: false, error: toError(error, "Failed to delete the role.") };
  }
}

// Project-scoped equivalents. The two scopes differ only by base path, but
// they are separate exported actions because a "use server" module cannot
// take a function as a parameter and stay serialisable across the boundary.

export async function duplicateProjectRoleProfile(
  orgSlug: string,
  projectId: number,
  input: { clone_from: number; code: string; name: string; description?: string }
): Promise<ActionResult<RoleProfile>> {
  try {
    const profile = await apiFetch<RoleProfile>(projectBase(projectId), {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: profile };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to duplicate the role.") };
  }
}

export async function updateProjectRoleProfile(
  orgSlug: string,
  projectId: number,
  profileId: number,
  input: Partial<{ name: string; description: string; grid: PermissionGrid; project_access: string }>
): Promise<ActionResult<RoleProfile>> {
  try {
    const profile = await apiFetch<RoleProfile>(`${projectBase(projectId)}${profileId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: profile };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to save the role.") };
  }
}

export async function deleteProjectRoleProfile(
  orgSlug: string,
  projectId: number,
  profileId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`${projectBase(projectId)}${profileId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete the role.") };
  }
}

// --- P3: hardening, inherited access, access review -----------------------

export async function getRecommendedPlan(orgSlug: string): Promise<ActionResult<RecommendedPlan>> {
  try {
    return {
      ok: true,
      data: await apiFetch<RecommendedPlan>(`${orgBase(orgSlug)}recommended/`),
    };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to compute the recommended roles.") };
  }
}

export async function applyRecommendedPlan(orgSlug: string): Promise<ActionResult<unknown>> {
  try {
    // `confirm` is required by the backend: an endpoint that reassigns every
    // role in an organization should not fire on an empty body.
    const data = await apiFetch<unknown>(`${orgBase(orgSlug)}recommended/`, {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to apply the recommended roles.") };
  }
}

export async function getInheritedAccess(
  orgSlug: string
): Promise<ActionResult<InheritedAccessEntry[]>> {
  try {
    const payload = await apiFetch<{ entries: InheritedAccessEntry[] }>(
      `/api/v1/organizations/${orgSlug}/inherited-access/`
    );
    return { ok: true, data: payload.entries };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load inherited access.") };
  }
}

export async function revokeInheritedAccess(
  orgSlug: string,
  membershipIds?: number[]
): Promise<ActionResult<{ revoked: { username: string }[] }>> {
  try {
    const data = await apiFetch<{ revoked: { username: string }[] }>(
      `/api/v1/organizations/${orgSlug}/inherited-access/`,
      {
        method: "POST",
        // No ids means "all of them"; the backend leaves owners and admins
        // alone either way.
        body: JSON.stringify(membershipIds ? { membership_ids: membershipIds } : {}),
      }
    );
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to revoke inherited access.") };
  }
}

export async function getAuditLog(
  orgSlug: string,
  filters: { event?: string; actor?: string } = {}
): Promise<ActionResult<AuditLogPage>> {
  const query = new URLSearchParams();
  if (filters.event) query.set("event", filters.event);
  if (filters.actor) query.set("actor", filters.actor);
  const suffix = query.toString() ? `?${query}` : "";
  try {
    return {
      ok: true,
      data: await apiFetch<AuditLogPage>(`/api/v1/organizations/${orgSlug}/audit/${suffix}`),
    };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the audit trail.") };
  }
}

export async function getAccessReview(orgSlug: string): Promise<ActionResult<AccessReviewRow[]>> {
  try {
    const payload = await apiFetch<{ rows: AccessReviewRow[] }>(
      `/api/v1/organizations/${orgSlug}/access-review/`
    );
    return { ok: true, data: payload.rows };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the access review.") };
  }
}
