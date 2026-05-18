import { notFound } from "next/navigation";
import { ApiError, apiFetch } from "@/lib/api/client";
import { type ProjectModule, can } from "@/types/authz";
import type { Project } from "@/types/project";

/**
 * The guard every module screen sits behind.
 *
 * The API already refuses a module the caller cannot see — but it refuses with
 * a 404 that each page threw as an unhandled `ApiError`, which Next renders as
 * a crash page. So typing the URL of a hidden module produced a 500-looking
 * screen rather than "not found", on 16 of the 18 project screens.
 *
 * Placed in a route-segment `layout.tsx` rather than in each page: the guard
 * then covers every nested route of the module (a datasource detail, a
 * document, an agent run) without each of them remembering to ask.
 *
 * It re-reads the project rather than trusting a prop because a layout has no
 * parent state to read from; the request is memoised by React within a single
 * render pass, so the shell's own fetch and this one are one round trip.
 */
export async function requireProjectModule(
  params: Promise<{ projectId: string }>,
  module: ProjectModule
): Promise<Project> {
  const { projectId } = await params;

  let project: Project;
  try {
    project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  }

  // Absent from the grid means the module does not exist for this caller —
  // the same answer the API gives, and deliberately not a 403 (§D-7).
  if (!can(project.my_permissions, module, "view")) notFound();

  return project;
}
