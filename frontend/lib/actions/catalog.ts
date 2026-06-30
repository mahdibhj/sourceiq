"use server";

import { revalidatePath } from "next/cache";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { DataSource } from "@/types/datasource";
import type {
  CatalogDataExport,
  DatasourceDashboard,
  DsColumn,
  DsTable,
  DsTableSummary,
  PendingDescriptions,
  SchemaPreview,
  SqlQueryConfig,
  TableRef,
  TableRelation,
} from "@/types/catalog";
import type { PreviewSample } from "@/types/sqldev";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export async function listDatasourcesForProject(projectId: number): Promise<ActionResult<DataSource[]>> {
  try {
    const page = await apiFetch<Paginated<DataSource>>(`/api/v1/projects/${projectId}/datasources/`);
    return { ok: true, data: page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load datasources.") };
  }
}

export async function listTables(datasourceId: number): Promise<ActionResult<DsTableSummary[]>> {
  try {
    // Unpaginated by design (see DataSourceTablesViewSet) — a plain array, not
    // {count, results} — so the introspect picker always sees every table.
    const tables = await apiFetch<DsTableSummary[]>(`/api/v1/datasources/${datasourceId}/tables/`);
    return { ok: true, data: tables };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load tables.") };
  }
}

export async function getTable(tableId: number): Promise<ActionResult<DsTable>> {
  try {
    const table = await apiFetch<DsTable>(`/api/v1/tables/${tableId}/`);
    return { ok: true, data: table };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load table.") };
  }
}

export async function updateTable(tableId: number, input: Partial<DsTable>): Promise<ActionResult<DsTable>> {
  try {
    const table = await apiFetch<DsTable>(`/api/v1/tables/${tableId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    revalidatePath("/orgs", "layout");
    return { ok: true, data: table };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update table.") };
  }
}

export async function getSchemaPreview(datasourceId: number): Promise<ActionResult<SchemaPreview>> {
  try {
    const result = await apiFetch<{ schemas: SchemaPreview }>(`/api/v1/datasources/${datasourceId}/schema-preview/`);
    return { ok: true, data: result.schemas };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to read schema.") };
  }
}

export async function triggerIntrospect(
  datasourceId: number,
  tables: TableRef[]
): Promise<ActionResult<{ status: string; deleted_count: number }>> {
  try {
    const result = await apiFetch<{ status: string; deleted_count: number }>(
      `/api/v1/datasources/${datasourceId}/introspect/`,
      { method: "POST", body: JSON.stringify({ tables }) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger introspection.") };
  }
}

export async function getDatasourceDashboard(datasourceId: number): Promise<ActionResult<DatasourceDashboard>> {
  try {
    const result = await apiFetch<DatasourceDashboard>(`/api/v1/datasources/${datasourceId}/dashboard/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load dashboard.") };
  }
}

export async function getCatalogDataExport(
  datasourceId: number,
  groups: string[]
): Promise<ActionResult<CatalogDataExport>> {
  try {
    const result = await apiFetch<CatalogDataExport>(
      `/api/v1/datasources/${datasourceId}/catalog-export/?groups=${encodeURIComponent(groups.join(","))}`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load catalog data.") };
  }
}

export async function getPendingDescriptions(datasourceId: number): Promise<ActionResult<PendingDescriptions>> {
  try {
    const result = await apiFetch<PendingDescriptions>(`/api/v1/datasources/${datasourceId}/pending-descriptions/`);
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load pending AI descriptions.") };
  }
}

export async function approveAllDescriptions(
  datasourceId: number
): Promise<ActionResult<{ tables: number; columns: number }>> {
  try {
    const result = await apiFetch<{ tables: number; columns: number }>(
      `/api/v1/datasources/${datasourceId}/approve-all-descriptions/`,
      { method: "POST" }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to approve all AI descriptions.") };
  }
}

export async function triggerProfileAll(
  datasourceId: number,
  scope: "all" | "unprofiled"
): Promise<ActionResult<{ status: string; count: number }>> {
  try {
    const result = await apiFetch<{ status: string; count: number }>(
      `/api/v1/datasources/${datasourceId}/profile-all/`,
      { method: "POST", body: JSON.stringify({ scope }) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger bulk profiling.") };
  }
}

export async function getSmallTablesCount(
  datasourceId: number,
  maxRows: number
): Promise<ActionResult<{ count: number }>> {
  try {
    const result = await apiFetch<{ count: number }>(
      `/api/v1/datasources/${datasourceId}/small-tables-count/?max_rows=${maxRows}`
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to count matching tables.") };
  }
}

export async function deleteSmallTables(
  datasourceId: number,
  maxRows: number
): Promise<ActionResult<{ count: number }>> {
  try {
    const result = await apiFetch<{ count: number }>(
      `/api/v1/datasources/${datasourceId}/delete-small-tables/`,
      { method: "POST", body: JSON.stringify({ max_rows: maxRows }) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to delete tables.") };
  }
}

export async function triggerProfile(tableId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/tables/${tableId}/profile/`, { method: "POST" });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger profiling.") };
  }
}

/** SQL Studio's "Select top 100 rows" — runs synchronously against the
 * table's live datasource, no QueryExec involved (SQL_DEV.md §14.2). */
export async function quickPreviewTable(tableId: number): Promise<ActionResult<PreviewSample>> {
  try {
    const sample = await apiFetch<PreviewSample>(`/api/v1/tables/${tableId}/quick-preview/`, { method: "POST" });
    return { ok: true, data: sample };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to preview table.") };
  }
}

export async function updateDatasourceDescription(
  datasourceId: number,
  input: { description: string; description_source: "manual" | "generated" }
): Promise<ActionResult<DataSource>> {
  try {
    const datasource = await apiFetch<DataSource>(`/api/v1/datasources/${datasourceId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: datasource };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update datasource description.") };
  }
}

export async function triggerNarrateDatasource(datasourceId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/datasources/${datasourceId}/narrate/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description.") };
  }
}

export async function triggerNarrateTables(
  datasourceId: number,
  force: boolean
): Promise<ActionResult<{ status: string; count: number }>> {
  try {
    const result = await apiFetch<{ status: string; count: number }>(
      `/api/v1/datasources/${datasourceId}/narrate-tables/`,
      { method: "POST", body: JSON.stringify({ force }) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description for tables.") };
  }
}

export async function triggerNarrateDatasourceColumns(
  datasourceId: number,
  force: boolean
): Promise<ActionResult<{ status: string; count: number }>> {
  try {
    const result = await apiFetch<{ status: string; count: number }>(
      `/api/v1/datasources/${datasourceId}/narrate-columns/`,
      { method: "POST", body: JSON.stringify({ force }) }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description for columns.") };
  }
}

export async function triggerNarrateTable(tableId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/tables/${tableId}/narrate/`, { method: "POST" });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description.") };
  }
}

export async function triggerNarrateTableColumns(tableId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/tables/${tableId}/narrate-columns/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description for columns.") };
  }
}

export async function triggerNarrateColumn(columnId: number): Promise<ActionResult<{ status: string }>> {
  try {
    const result = await apiFetch<{ status: string }>(`/api/v1/columns/${columnId}/narrate/`, { method: "POST" });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to trigger AI description.") };
  }
}

export async function updateColumn(columnId: number, input: Partial<DsColumn>): Promise<ActionResult<DsColumn>> {
  try {
    const column = await apiFetch<DsColumn>(`/api/v1/columns/${columnId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: column };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update column.") };
  }
}

export async function listRelations(tableId: number): Promise<ActionResult<TableRelation[]>> {
  try {
    const page = await apiFetch<Paginated<TableRelation>>(`/api/v1/tables/${tableId}/relations/`);
    return { ok: true, data: page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load relations.") };
  }
}

export async function createRelation(input: {
  from_column: number;
  to_column: number;
  relation_type: string;
}): Promise<ActionResult<TableRelation>> {
  try {
    const relation = await apiFetch<TableRelation>("/api/v1/relations/", {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: relation };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create relation.") };
  }
}

export async function updateRelation(
  relationId: number,
  input: Partial<Pick<TableRelation, "is_validated" | "relationship_role" | "relation_type">>
): Promise<ActionResult<TableRelation>> {
  try {
    const relation = await apiFetch<TableRelation>(`/api/v1/relations/${relationId}/`, {
      method: "PATCH",
      body: JSON.stringify(input),
    });
    return { ok: true, data: relation };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to update relation.") };
  }
}

export async function validateAllRelations(tableId: number): Promise<ActionResult<{ updated: number }>> {
  try {
    const result = await apiFetch<{ updated: number }>(`/api/v1/tables/${tableId}/relations/validate-all/`, {
      method: "POST",
    });
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to validate relations.") };
  }
}

export async function importRelations(
  datasourceId: number,
  formData: FormData
): Promise<ActionResult<{ created: number; errors: { row: number; error: string }[] }>> {
  try {
    formData.set("datasource_id", String(datasourceId));
    const result = await apiFetch<{ created: number; errors: { row: number; error: string }[] }>(
      "/api/v1/relations/import/",
      { method: "POST", body: formData }
    );
    return { ok: true, data: result };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to import relations.") };
  }
}

export async function listQueryConfigs(datasourceId: number): Promise<ActionResult<SqlQueryConfig[]>> {
  try {
    const page = await apiFetch<Paginated<SqlQueryConfig>>(`/api/v1/datasources/${datasourceId}/query-configs/`);
    return { ok: true, data: page.results };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load query configs.") };
  }
}

export async function createQueryConfig(
  datasourceId: number,
  input: { name: string; purpose: string; query_text: string }
): Promise<ActionResult<SqlQueryConfig>> {
  try {
    const config = await apiFetch<SqlQueryConfig>(`/api/v1/datasources/${datasourceId}/query-configs/`, {
      method: "POST",
      body: JSON.stringify(input),
    });
    return { ok: true, data: config };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to create query config.") };
  }
}
