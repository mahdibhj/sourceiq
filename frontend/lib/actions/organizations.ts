"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Organization, OrganizationMember, OrganizationPlan, OrganizationRole } from "@/types/organization";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function getOrganization(slug: string): Promise<ActionResult<Organization>> {
  try {
    const org = await apiFetch<Organization>(`/api/v1/organizations/${slug}/`);
    return { ok: true, data: org };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load organization.") };
  }
}

export async function createOrganization(input: {
  name: string;
  slug?: string;
  plan: OrganizationPlan;
}): Promise<ActionResult<Organization>> {
  try {
    const org = await apiFetch<Organization>("/api/v1/organizations/", {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs");
    return { ok: true, data: org };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create organization.") };
  }
}

export async function updateOrganization(
  slug: string,
  input: Partial<{ name: string; slug: string; plan: OrganizationPlan; is_active: boolean }>
): Promise<ActionResult<Organization>> {
  try {
    const org = await apiFetch<Organization>(`/api/v1/organizations/${slug}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs");
    revalidatePath(`/orgs/${slug}/settings`);
    if (input.slug && input.slug !== slug) revalidatePath(`/orgs/${input.slug}/settings`);
    return { ok: true, data: org };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update organization.") };
  }
}

export async function inviteMember(
  orgSlug: string,
  input: { email: string; role: OrganizationRole; role_profile?: number | null }
): Promise<ActionResult<OrganizationMember>> {
  try {
    const member = await apiFetch<OrganizationMember>(`/api/v1/organizations/${orgSlug}/members/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: member };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to invite member.") };
  }
}

export async function updateMemberRole(
  orgSlug: string,
  memberId: number,
  input: { role: OrganizationRole; role_profile?: number | null }
): Promise<ActionResult<OrganizationMember>> {
  try {
    const member = await apiFetch<OrganizationMember>(`/api/v1/organizations/${orgSlug}/members/${memberId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: member };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update role.") };
  }
}

export async function removeMember(orgSlug: string, memberId: number): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/organizations/${orgSlug}/members/${memberId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/settings`);
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to remove member.") };
  }
}
