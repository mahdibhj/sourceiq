import { notFound } from "next/navigation";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Organization } from "@/types/organization";
import type { Project } from "@/types/project";
import { ProjectSidebar } from "./project-sidebar";

export default async function ProjectLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;

  let project: Project;
  try {
    project = await apiFetch<Project>(`/api/v1/projects/${projectId}/`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  }

  // Best-effort — org name is a display nicety in the sidebar header, not a
  // gate on the page itself (same lenient precedent as AppHeader's
  // useOrganization, which just omits the breadcrumb segment on failure).
  let organization: Organization | null = null;
  try {
    organization = await apiFetch<Organization>(`/api/v1/organizations/${orgSlug}/`);
  } catch {
    organization = null;
  }

  const base = `/orgs/${orgSlug}/projects/${projectId}`;

  return (
    <div className="flex h-screen">
      <ProjectSidebar
        base={base}
        orgSlug={orgSlug}
        orgName={organization?.name ?? orgSlug}
        projectName={project.name}
        permissions={project.my_permissions}
      />
      {/* `modern-scrollbar`: the page-level scrollbar was the browser default
          while every panel inside the app already used the themed one.
          One class here covers every project
          screen rather than each of them re-declaring it. */}
      <main className="modern-scrollbar flex-1 overflow-y-auto p-6">{children}</main>
    </div>
  );
}
