"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type {
  DashboardBreakdown,
  DashboardTile,
  Project,
  ProjectMember,
  ProjectRole,
  ProjectStatus,
  TokenDimension,
} from "@/types/project";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function getProject(projectId: number): Promise<ActionResult<Project>> {
  try {
    const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
    return { ok: true, data: project };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load project.") };
  }
}

/** Per-tile breakdown chart for the Dashboard's stat tiles — `dimension` is
 * only meaningful (and required by the backend to default correctly) for the
 * `"tokens"` tile, which supports several grouping dimensions. */
export async function getDashboardBreakdown(
  projectId: number,
  tile: DashboardTile,
  dimension?: TokenDimension
): Promise<ActionResult<DashboardBreakdown>> {
  try {
    const query = dimension ? `?dimension=${encodeURIComponent(dimension)}` : "";
    const breakdown = await apiFetch<DashboardBreakdown>(
      `/api/v1/projects/${projectId}/dashboard/breakdown/${tile}/${query}`
    );
    return { ok: true, data: breakdown };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load breakdown.") };
  }
}

export async function createProject(
  orgSlug: string,
  input: { name: string; description?: string }
): Promise<ActionResult<Project>> {
  try {
    const project = await apiFetch<Project>(`/api/v1/organizations/${orgSlug}/projects/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects`);
    return { ok: true, data: project };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create project.") };
  }
}

export async function updateProject(
  orgSlug: string,
  projectId: number,
  input: Partial<{ name: string; description: string; status: ProjectStatus }>
): Promise<ActionResult<Project>> {
  try {
    const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects`);
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}`);
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: project };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update project.") };
  }
}

export async function addProjectMember(
  orgSlug: string,
  projectId: number,
  input: { email: string; role: ProjectRole; role_profile?: number | null }
): Promise<ActionResult<ProjectMember>> {
  try {
    const member = await apiFetch<ProjectMember>(`/api/v1/projects/${projectId}/members/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: member };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to add member.") };
  }
}

export async function updateProjectMemberRole(
  orgSlug: string,
  projectId: number,
  memberId: number,
  input: { role: ProjectRole; role_profile?: number | null }
): Promise<ActionResult<ProjectMember>> {
  try {
    const member = await apiFetch<ProjectMember>(`/api/v1/projects/${projectId}/members/${memberId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: member };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update role.") };
  }
}

export async function removeProjectMember(
  orgSlug: string,
  projectId: number,
  memberId: number
): Promise<ActionResult<null>> {
  try {
    await apiFetch<null>(`/api/v1/projects/${projectId}/members/${memberId}/`, { method: "DELETE" });
    revalidatePath(`/orgs/${orgSlug}/projects/${projectId}/settings`);
    return { ok: true, data: null };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to remove member.") };
  }
}
