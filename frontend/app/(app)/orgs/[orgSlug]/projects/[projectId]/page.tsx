import { StatusPill } from "@/components/ui/status-pill";
import { apiFetch } from "@/lib/api/client";
import type { Project, ProjectDashboardStats, ProjectStatus } from "@/types/project";
import { DashboardStatTiles } from "./dashboard-stat-tiles";

const STATUS_TONE: Record<ProjectStatus, "success" | "neutral" | "warning"> = {
  active: "success",
  draft: "neutral",
  archived: "warning",
};

export default async function ProjectDashboardPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { projectId } = await params;
  const [project, stats] = await Promise.all([
    apiFetch<Project>(`/api/v1/projects/${projectId}/`),
    apiFetch<ProjectDashboardStats>(`/api/v1/projects/${projectId}/dashboard/`),
  ]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-muted-foreground">{project.description || "No description"}</p>
        <StatusPill tone={STATUS_TONE[project.status]}>{project.status}</StatusPill>
      </div>

      <DashboardStatTiles projectId={Number(projectId)} stats={stats} />
    </div>
  );
}
