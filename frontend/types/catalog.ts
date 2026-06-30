import type { DataSource } from "./datasource";

export type SchemaPreviewEntry = { schema_name: string; tables: string[] };
export type SchemaPreview = SchemaPreviewEntry[];
export type TableRef = { schema_name: string; table_name: string };

export type DescriptionSource = "generated" | "manual" | "imported" | "";
export type TableRole = "transaction" | "event_log" | "snapshot" | "reference" | "bridge" | "unknown";
export type Freshness = "real_time" | "hourly" | "daily" | "weekly" | "static" | "unknown";
export type DocumentationStatus = "not_started" | "draft" | "ready";
export type RelationType = "one_to_many" | "many_to_one" | "one_to_one" | "many_to_many";
export type RelationSource = "generated" | "manual" | "imported";
export type RelationshipRole = "fact_to_dimension" | "dimension_hierarchy" | "lookup" | "self_referencing" | "unknown";

export type ProfilingStats = {
  null_count?: number;
  distinct_count?: number;
  min?: string | number | null;
  max?: string | number | null;
  distinct_values?: (string | number)[];
};

export type DsColumn = {
  id: number;
  ds_table: number;
  name: string;
  data_type: string;
  ordinal_position: number;
  is_nullable: boolean;
  is_primary_key: boolean;
  description: string;
  description_source: DescriptionSource;
  ai_description: string;
  profiling_stats: ProfilingStats | null;
  null_percentage: number | null;
  distinct_percentage: number | null;
  value_domain: (string | number)[] | null;
};

export type Readiness = {
  status: DocumentationStatus;
  checks?: {
    has_grain: boolean;
    has_business_key: boolean;
    relations_acknowledged: boolean;
  };
};

export type DsTableSummary = {
  id: number;
  datasource: number;
  schema_name: string;
  table_name: string;
  row_count: number | null;
  is_documented: boolean;
  table_role: TableRole;
  documentation_status: DocumentationStatus;
  /** For a table read from an API: its endpoint, the JSON path inside the
   * records ("" for the endpoint's own table) and, for a child table, the
   * table it was split from. Null for a database table (API_DATASOURCES.md). */
  api_source: { endpoint: string; path: string; json_path: string; parent: string | null } | null;
  created_at: string;
  updated_at: string;
};

/** Present when the statistics were computed on a sample of an API's records
 * rather than on every row (API_DATASOURCES.md). */
export type SampleBasis = { records: number; complete: boolean };

export type DsTable = DsTableSummary & {
  description: string;
  description_source: DescriptionSource;
  ai_description: string;
  profiling_data: { sample_rows?: Record<string, unknown>[]; sample_basis?: SampleBasis } | null;
  grain: string;
  business_entity: string;
  freshness: Freshness;
  is_append_only: boolean;
  readiness: Readiness;
  columns: DsColumn[];
};

export type TableRelation = {
  id: number;
  from_column: number;
  from_column_name: string;
  from_table_name: string;
  from_table_id: number;
  to_column: number;
  to_column_name: string;
  to_table_name: string;
  to_table_id: number;
  relation_type: RelationType;
  source: RelationSource;
  confidence: number | null;
  is_validated: boolean;
  relationship_role: RelationshipRole;
  created_at: string;
};

export type SqlQueryConfig = {
  id: number;
  datasource: number;
  name: string;
  purpose: "introspection" | "profiling" | "documentation";
  query_text: string;
  parameters: Record<string, unknown>;
  is_active: boolean;
  created_at: string;
};

export type PendingTableItem = {
  id: number;
  schema_name: string;
  table_name: string;
  ai_description: string;
};

export type PendingColumnItem = {
  id: number;
  ds_table: number;
  schema_name: string;
  table_name: string;
  name: string;
  ai_description: string;
};

export type PendingDescriptions = {
  tables: PendingTableItem[];
  columns: PendingColumnItem[];
};

export type DatasourceDashboard = {
  description: string;
  description_source: DescriptionSource;
  ai_description: string;
  schema_count: number | null;
  total_tables_in_source: number | null;
  schema_preview_error: string | null;
  introspected_table_count: number;
  profiled_table_count: number;
  not_profiled_table_count: number;
  empty_table_count: number;
  narrated_table_count: number;
  total_column_count: number;
  narrated_column_count: number;
  fully_null_column_count: number;
  relations_total: number;
  relations_acknowledged: number;
  relations_pending: number;
};

// DataSourceCatalogExportView's response — one
// key per requested `groups` value, entirely absent (not an empty array) if
// that group wasn't requested. Powers Agents Studio's Catalog Data node
// config and Agents Workspace's execution-view "See all data" JSON page.
export type CatalogDataExport = {
  datasource?: DataSource;
  tables?: DsTableSummary[];
  columns?: DsColumn[];
  relations?: TableRelation[];
};
