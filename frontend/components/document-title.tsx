"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { useOrganization } from "@/hooks/useOrganizations";
import { useProject } from "@/hooks/useProjects";

// Screen labels mirror ProjectSidebar's nav items (project-sidebar.tsx) plus
// the routes outside the project shell (org list/settings, auth pages).
const SCREEN_LABELS: Record<string, string> = {
  datasources: "Data Sources",
  discovery: "Discovery",
  catalog: "Schema Explorer",
  profiling: "Data Profiling",
  quality: "Quality & Integrity",
  relationships: "Relationships",
  lineage: "Data Lineage",
  graph: "Knowledge Graph",
  kpis: "Business Rules & KPIs",
  sqldev: "SQL Intelligence",
  documentation: "Documentation",
  "agents-studio": "Agents Studio",
  "agents-workspace": "Agents Workspace",
  settings: "Settings",
};

const DEFAULT_TITLE = "SourceIQ";

export function DocumentTitle() {
  const pathname = usePathname();
  const segments = pathname.split("/").filter(Boolean);

  const orgSlug = segments[0] === "orgs" ? segments[1] : undefined;
  const projectIdSegment = segments[0] === "orgs" && segments[2] === "projects" ? segments[3] : undefined;
  const projectId = projectIdSegment && /^\d+$/.test(projectIdSegment) ? Number(projectIdSegment) : undefined;

  const { data: organization } = useOrganization(orgSlug);
  const { data: project } = useProject(projectId);

  useEffect(() => {
    let screenLabel: string | undefined;

    if (projectId !== undefined) {
      // Segment right after the numeric projectId, e.g. .../projects/42/catalog
      const screenSegment = segments[4];
      screenLabel = screenSegment ? SCREEN_LABELS[screenSegment] : "Overview";
    } else if (orgSlug && segments[2] === "settings") {
      screenLabel = "Organization Settings";
    } else if (orgSlug && segments[2] === "projects") {
      screenLabel = "Projects";
    } else if (segments[0] === "orgs") {
      screenLabel = "Organizations";
    } else if (segments[0] === "login") {
      screenLabel = "Login";
    } else if (segments[0] === "register") {
      screenLabel = "Register";
    }

    if (screenLabel && project) {
      document.title = `${screenLabel} · ${project.name}`;
    } else if (screenLabel) {
      document.title = screenLabel;
    } else {
      document.title = DEFAULT_TITLE;
    }
  }, [pathname, project, organization, projectId, orgSlug, segments]);

  return null;
}
