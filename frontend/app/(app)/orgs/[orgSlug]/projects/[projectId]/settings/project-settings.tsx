"use client";

import { RolesTab } from "@/components/roles-tab";
import { Tabs } from "@/components/ui/tabs";
import { can } from "@/types/authz";
import type { LLMCallLog, LLMProviderConfig } from "@/types/llm";
import type { Project, ProjectMember } from "@/types/project";
import { AILogs } from "./ai-logs";
import { AISettings } from "./ai-settings";
import { GeneralSettingsForm } from "./general-settings-form";
import { MembersTable } from "./members-table";

export function ProjectSettings({
  orgSlug,
  project,
  members,
  llmConfigs,
  llmLogs,
}: {
  orgSlug: string;
  project: Project;
  members: ProjectMember[];
  llmConfigs: LLMProviderConfig[];
  llmLogs: LLMCallLog[];
}) {
  const canManage = can(project.my_permissions, "project_settings", "edit");
  // `manage` on project settings covers the two privileged surfaces of this
  // screen: replacing an LLM provider key (the verb that reaches secrets), and
  // deciding what a role means. An architect may trigger AI actions all day
  // without being able to rotate the key that pays for them, nor to widen the
  // role they hold (ROLES_AND_PERMISSIONS.md).
  const canManageKeys = can(project.my_permissions, "project_settings", "manage");

  return (
    <Tabs
      tabs={[
        {
          value: "general",
          label: "General",
          content: <GeneralSettingsForm orgSlug={orgSlug} project={project} canManage={canManage} />,
        },
        {
          value: "members",
          label: "Members",
          content: (
            <MembersTable orgSlug={orgSlug} projectId={project.id} members={members} canManage={canManage} />
          ),
        },
        {
          value: "ai",
          label: "AI",
          content: (
            <AISettings orgSlug={orgSlug} projectId={project.id} configs={llmConfigs} canManage={canManageKeys} />
          ),
        },
        {
          value: "roles",
          label: "Roles",
          // Same screen as the organization's, in project scope: it
          // administers the roles that exist only inside this project, and
          // lists the organization's read-only so they can still be assigned
          // (ROLES_AND_PERMISSIONS.md).
          content: (
            <RolesTab orgSlug={orgSlug} projectId={project.id} canManage={canManageKeys} />
          ),
        },
        {
          value: "ai-logs",
          label: "AI Logs",
          content: <AILogs projectId={project.id} logs={llmLogs} />,
        },
      ]}
    />
  );
}
