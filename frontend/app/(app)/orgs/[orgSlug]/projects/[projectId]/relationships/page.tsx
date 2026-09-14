import { apiFetch } from "@/lib/api/client";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { RelationshipsExplorer } from "./relationships-explorer";

export default async function RelationshipsPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  // Reads the resolved grid, never a role code: validating a relation is a
  // catalog edit, the same right the Schema Explorer's Relations tab needs.
  const canEdit = can(project.my_permissions, "catalog", "edit");
  return <RelationshipsExplorer orgSlug={orgSlug} projectId={project.id} canEdit={canEdit} />;
}
