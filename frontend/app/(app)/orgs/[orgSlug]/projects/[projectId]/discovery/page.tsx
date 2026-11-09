import { apiFetch } from "@/lib/api/client";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { DiscoveryExplorer } from "./discovery-explorer";

export default async function DiscoveryPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  // Introspection connects to the source and rewrites the catalog from it — an
  // execution (`catalog: run`), exactly what the introspect endpoint requires.
  const canRun = can(project.my_permissions, "catalog", "run");
  const canViewDatasources = can(project.my_permissions, "datasources", "view");
  return (
    <DiscoveryExplorer
      orgSlug={orgSlug}
      projectId={project.id}
      canRun={canRun}
      canViewDatasources={canViewDatasources}
    />
  );
}
