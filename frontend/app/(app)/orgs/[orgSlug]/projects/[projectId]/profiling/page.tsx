import { apiFetch } from "@/lib/api/client";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { ProfilingExplorer } from "./profiling-explorer";

export default async function ProfilingPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  // Profiling reads the client's data table by table — an execution, the same
  // `catalog: run` right the profile endpoints require.
  const canRun = can(project.my_permissions, "catalog", "run");
  return <ProfilingExplorer orgSlug={orgSlug} projectId={project.id} canRun={canRun} />;
}
