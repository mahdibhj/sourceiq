import { apiFetch } from "@/lib/api/client";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { QualityExplorer } from "./quality-explorer";

export default async function QualityPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  // Reads the resolved grid, never a role code: declaring rules is a catalog
  // edit, running them against a source is a catalog run.
  return (
    <QualityExplorer
      orgSlug={orgSlug}
      projectId={project.id}
      canEdit={can(project.my_permissions, "catalog", "edit")}
      canRun={can(project.my_permissions, "catalog", "run")}
    />
  );
}
