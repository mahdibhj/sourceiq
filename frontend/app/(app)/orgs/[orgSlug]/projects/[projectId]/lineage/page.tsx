import { apiFetch } from "@/lib/api/client";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { LineageExplorer } from "./lineage-explorer";

export default async function LineagePage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  // Scanning a source's views and procedures connects to it — an execution,
  // the same `sqldev: run` right the scan endpoint requires.
  const canScan = can(project.my_permissions, "sqldev", "run");
  return <LineageExplorer orgSlug={orgSlug} projectId={project.id} canScan={canScan} />;
}
