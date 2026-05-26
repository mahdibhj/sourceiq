import { apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { LLMCallLog, LLMProviderConfig } from "@/types/llm";
import type { Project, ProjectMember } from "@/types/project";
import { ProjectSettings } from "./project-settings";

export default async function ProjectSettingsPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const [project, membersPage, llmConfigsPage, llmLogsPage] = await Promise.all([
    apiFetch<Project>(`/api/v1/projects/${projectId}/`),
    apiFetch<Paginated<ProjectMember>>(`/api/v1/projects/${projectId}/members/`),
    apiFetch<Paginated<LLMProviderConfig>>(`/api/v1/projects/${projectId}/llm-configs/`),
    apiFetch<Paginated<LLMCallLog>>(`/api/v1/projects/${projectId}/llm-logs/`),
  ]);

  return (
    <ProjectSettings
      orgSlug={orgSlug}
      project={project}
      members={membersPage.results}
      llmConfigs={llmConfigsPage.results}
      llmLogs={llmLogsPage.results}
    />
  );
}
