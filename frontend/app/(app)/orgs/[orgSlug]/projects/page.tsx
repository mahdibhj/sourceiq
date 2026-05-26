import { apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { Project } from "@/types/project";
import { ProjectsList } from "./projects-list";

export default async function ProjectsPage({ params }: { params: Promise<{ orgSlug: string }> }) {
  const { orgSlug } = await params;
  const page = await apiFetch<Paginated<Project>>(`/api/v1/organizations/${orgSlug}/projects/`);

  return <ProjectsList orgSlug={orgSlug} projects={page.results} />;
}
