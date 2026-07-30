import type { ColumnLineageItem, ColumnLineageMeta } from "@/types/lineage";

export type QueryExecStatus = "draft" | "generated" | "final" | "failed";
export type MessageRole = "user" | "assistant";

export type QueryExecMessage = {
  id: number;
  role: MessageRole;
  content: string;
  created_at: string;
};

export type PreviewSample = {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  /** Only for an API datasource: what the preview read from the API before
   * running the query in DuckDB (API_DATASOURCES.md). */
  source_sample?: SourceSample;
};

export type SourceSample = {
  tables: Record<string, { records: number; complete: boolean; values_dropped?: number }>;
  requests: number;
  elapsed_ms: number;
};

export type RelevantTable = {
  id: number;
  schema_name: string;
  table_name: string;
  documentation_status: "not_started" | "draft" | "ready";
  description: string;
};

export type QueryExecListItem = {
  id: number;
  project: number;
  datasource: number;
  datasource_name: string;
  /** Position among its datasource's worksheets — the worksheet is named
   * after it everywhere (SQL_DEV.md §17). Server-assigned and stable, so it
   * survives other worksheets being archived. */
  table_seq: number;
  status: QueryExecStatus;
  is_archived: boolean;
  archived_at: string | null;
  updated_at: string;
};

export type QueryExec = {
  id: number;
  project: number;
  datasource: number;
  datasource_name: string;
  dialect_code: string;
  dialect_name: string;
  /** See QueryExecListItem.table_seq — the worksheet's "Query n" name. */
  table_seq: number;
  llm_provider: "claude" | "chatgpt" | "";
  prompt: string;
  source_sql: string;
  status: QueryExecStatus;
  preview_sample: PreviewSample | null;
  execution_log: string;
  executed_at: string | null;
  can_finalize: boolean;
  relevant_tables: number[];
  relevant_tables_detail: RelevantTable[];
  messages: QueryExecMessage[];
  is_archived: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
};

/** A catalogued source table the worksheet's current SQL reads. */
export type QueryExecLineageTable = {
  id: number;
  schema_name: string;
  table_name: string;
  /** The reference as written in the SQL. */
  reference: string;
};

/** The source tables the worksheet's SQL reads — parsed, never executed.
 * `unresolved` are references matching no catalogued table; `ambiguous`
 * match more than one. */
export type QueryExecLineage = {
  tables: QueryExecLineageTable[];
  unresolved: string[];
  ambiguous: string[];
  /** Column-level lineage (SQL_DEV.md §7): each output column ← its source columns. */
  columns: ColumnLineageItem[];
  column_lineage: ColumnLineageMeta;
};
