import type { KpiStatus } from "@/types/kpis";

/** `GET /api/v1/projects/{id}/lineage/` — which source columns each KPI is
 * computed from, which source tables each final SQL query reads, and which
 * tables each view/procedure/function of the sources reads and writes.
 * Rejected or archived KPIs and non-final or archived queries are left out
 * server-side; SQL and definitions are parsed, never executed. */

export type LineageKpiRole = "numerator" | "denominator" | "filter" | "grouping";
export type LineageAggregation = "sum" | "avg" | "count" | "count_distinct" | "min" | "max" | "none";

export type LineageKpiColumn = {
  column_id: number;
  column: string;
  table_id: number;
  /** "schema.table" */
  table: string;
  datasource_id: number;
  datasource: string;
  role: LineageKpiRole;
  aggregation: LineageAggregation;
};

export type LineageKpi = {
  id: number;
  name: string;
  status: KpiStatus;
  columns: LineageKpiColumn[];
};

export type LineageQueryTable = {
  id: number;
  /** "schema.table" */
  table: string;
  /** The reference as written in the SQL. */
  reference: string;
};

/** One source column an output column is computed from (`column_lineage.py`,
 * SQL_DEV.md §7). Unresolved and ambiguous sources carry no catalog ids — a
 * name the parser cannot pin to exactly one catalogued column is never guessed. */
export type ColumnLineageSource = {
  status: "resolved" | "unresolved" | "ambiguous";
  /** "schema.table.column" (catalog spelling when resolved), or as written. */
  reference: string;
  table_id: number | null;
  /** "schema.table" when resolved. */
  table: string | null;
  column_id: number | null;
  column: string | null;
};

export type ColumnLineageItem = {
  /** The output column's name. "*" or "alias.*" when a star could not be expanded. */
  output: string;
  /** "direct": carried through unchanged; "derived": computed by an expression. */
  transformation: "direct" | "derived";
  /** Empty for a constant or COUNT(*). */
  sources: ColumnLineageSource[];
};

/** "ok": every source pinned; "partial": some source unresolved/ambiguous or a
 * star not expanded; "failed": not parsed or not one SELECT (`error` says why);
 * "empty": no SQL. */
export type ColumnLineageStatus = "ok" | "partial" | "failed" | "empty";

export type ColumnLineageMeta = {
  status: ColumnLineageStatus;
  error: string;
  warnings: string[];
};

/** As stored on a view (`SourceRoutine.column_lineage`). */
export type ColumnLineageResult = ColumnLineageMeta & { columns: ColumnLineageItem[] };

export type LineageQuery = {
  id: number;
  name: string;
  datasource_id: number;
  datasource: string;
  tables: LineageQueryTable[];
  unresolved: string[];
  ambiguous: string[];
  /** Column-level lineage: each output column ← its source columns. */
  columns: ColumnLineageItem[];
  column_lineage: ColumnLineageMeta;
};

export type RoutineKind = "view" | "procedure" | "function";

/** One table reference found in a routine's definition, resolved against the
 * catalog when served. Ambiguous and unresolved references carry no table —
 * a name present in several schemas is never guessed. */
export type RoutineTableRef = {
  /** As written in the definition. */
  reference: string;
  status: "resolved" | "unresolved" | "ambiguous";
  table_id: number | null;
  /** "schema.table" when resolved. */
  table: string | null;
};

/** A view, stored procedure or function read from a source (SQL_DEV.md §18).
 * Its definition was analysed statically — never executed. */
export type SourceRoutine = {
  id: number;
  datasource_id: number;
  /** Present in the project lineage and the detail, not in a datasource list. */
  datasource?: string;
  schema_name: string;
  name: string;
  /** Identity arguments of a PostgreSQL function (overloads); "" otherwise. */
  signature: string;
  kind: RoutineKind;
  /** The catalogued table of the same name, for a view that was introspected. */
  table_id: number | null;
  reads: RoutineTableRef[];
  writes: RoutineTableRef[];
  /** Other procedures it calls. */
  calls: string[];
  /** What the static reading could not see (dynamic SQL, no definition…). */
  warnings: string[];
  /** Views only: their columns traced to source columns. Null for procedures and functions. */
  column_lineage: ColumnLineageResult | null;
  fetched_at: string;
};

export type SourceRoutineDetail = SourceRoutine & { datasource: string; definition: string };

export type RoutineScanStatus = "queued" | "running" | "success" | "failed";

/** The last routine scan of one datasource. `status` is null when it was never scanned. */
export type RoutineScanState = {
  datasource_id: number;
  datasource: string;
  /** False for an API datasource or an engine without a connector. */
  supported: boolean;
  status: RoutineScanStatus | null;
  error: string;
  routine_count: number;
  /** The source held more objects than the scan reads: the list is partial. */
  truncated: boolean;
  requested_at: string | null;
  finished_at: string | null;
};

export type ProjectLineage = {
  kpis: LineageKpi[];
  queries: LineageQuery[];
  routines: SourceRoutine[];
  routine_scans: RoutineScanState[];
};
