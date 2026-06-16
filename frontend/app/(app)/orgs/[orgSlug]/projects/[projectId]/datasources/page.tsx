import { apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { DataSource, DBType } from "@/types/datasource";
import { can } from "@/types/authz";
import type { Project } from "@/types/project";
import { DataSourcesList } from "./datasources-list";

export default async function DataSourcesPage({
  params,
}: {
  params: Promise<{ orgSlug: string; projectId: string }>;
}) {
  const { orgSlug, projectId } = await params;
  const [project, datasourcesPage, dbTypesPage] = await Promise.all([
    apiFetch<Project>(`/api/v1/projects/${projectId}/`),
    apiFetch<Paginated<DataSource>>(`/api/v1/projects/${projectId}/datasources/`),
    apiFetch<Paginated<DBType>>("/api/v1/db-types/"),
  ]);

  // Reads the resolved grid, never the role codes: a custom role that grants
  // Datasources must work here without this line ever being touched again.
  const canManage = can(project.my_permissions, "datasources", "edit");
  // Creating a datasource, or changing its connection (a secret, the host,
  // the URL), is `manage`: it touches a secret (ROLES_AND_PERMISSIONS.md).
  const canManageConnection = can(project.my_permissions, "datasources", "manage");

  return (
    <DataSourcesList
      orgSlug={orgSlug}
      projectId={project.id}
      datasources={datasourcesPage.results}
      dbTypes={dbTypesPage.results}
      canManage={canManage}
      canManageConnection={canManageConnection}
    />
  );
}
