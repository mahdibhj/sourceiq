import type { DocumentationStatus } from "./catalog";

/** `GET /api/v1/projects/{id}/profiling/` — profiling coverage of every
 * catalogued table, read from what profiling already stored (no query reaches
 * a source). Column statistics stay on `GET /tables/{id}/`. */

export type ProfilingTable = {
  id: number;
  schema_name: string;
  table_name: string;
  row_count: number | null;
  /** True once the table has a row count. */
  profiled: boolean;
  column_count: number;
  profiled_column_count: number;
  /** Columns whose null share reaches `null_heavy_threshold_percent`. */
  null_heavy_column_count: number;
  documentation_status: DocumentationStatus;
  /** A table split out of an API record (API_DATASOURCES.md). */
  is_api_child: boolean;
};

export type ProfilingDatasource = {
  id: number;
  name: string;
  db_type: string;
  source_kind: "sql" | "api";
  table_count: number;
  profiled_count: number;
  null_heavy_column_count: number;
  tables: ProfilingTable[];
};

export type ProjectProfiling = {
  null_heavy_threshold_percent: number;
  table_count: number;
  profiled_count: number;
  datasources: ProfilingDatasource[];
};
