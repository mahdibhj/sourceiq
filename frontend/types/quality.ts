/** Quality & Integrity findings — `GET /api/v1/projects/{id}/quality/`
 * (`apps.catalog.quality`). Built from stored profiling only: no query ever
 * hits a source to produce them. */

export type QualityTableRef = {
  table_id: number;
  datasource_id: number;
  datasource: string;
  /** "schema.table" */
  table: string;
};

export type QualityColumnRef = QualityTableRef & {
  column_id: number;
  column: string;
};

export type MostlyNullColumn = QualityColumnRef & {
  null_percent: number;
};

export type QualityReport = {
  table_count: number;
  profiled_count: number;
  not_profiled: QualityTableRef[];
  empty_tables: QualityTableRef[];
  without_primary_key: QualityTableRef[];
  /** Sorted worst first. */
  mostly_null: MostlyNullColumn[];
  constant_columns: QualityColumnRef[];
};

/** Summary of configured rules and orphan checks — the `checks` key of the
 * same endpoint. Counts are over each rule's / relation's latest result. */
export type QualityChecksSummary = {
  rule_count: number;
  enabled_rule_count: number;
  /** ISO timestamp of the most recent check, null when nothing ever ran. */
  last_run_at: string | null;
  passed: number;
  failed: number;
  error: number;
  relations_checkable: number;
  relations_not_checkable: number;
  /** Checkable relations whose latest check found orphan child values. */
  orphan_relations: number;
};

export type QualityReportWithChecks = QualityReport & { checks?: QualityChecksSummary };

/** Configurable quality rules — `apps.catalog.quality_checks`. Unlike the
 * findings above, checking a rule runs one bounded read-only COUNT query
 * against the source. */
export type QualityRuleType =
  | "not_null"
  | "unique"
  | "accepted_values"
  | "range"
  | "regex"
  | "like"
  | "row_count_min"
  | "custom_sql";

export type QualitySeverity = "info" | "warning" | "error";

export type QualityRuleParams = {
  values?: (string | number)[];
  min?: string | number | null;
  max?: string | number | null;
  pattern?: string;
  min_rows?: number;
  sql?: string;
};

export type QualityCheckStatus = "passed" | "failed" | "error";

export type QualityCheckResult = {
  id: number;
  kind: "rule" | "referential_integrity";
  rule: number | null;
  relation: number | null;
  datasource: number;
  status: QualityCheckStatus;
  violating_count: number | null;
  /** The table's row count, for `row_count_min`. */
  observed_value: number | null;
  /** Empty when the data source's exposure policy forbids reading values. */
  sample_values: unknown[];
  error_message: string;
  executed_sql: string;
  duration_ms: number | null;
  checked_at: string;
};

export type QualityRule = {
  id: number;
  ds_table: number;
  column: number | null;
  datasource_id: number;
  datasource_name: string;
  table_name: string;
  column_name: string | null;
  rule_type: QualityRuleType;
  params: QualityRuleParams;
  severity: QualitySeverity;
  is_enabled: boolean;
  description: string;
  created_by: number | null;
  created_by_username: string | null;
  created_at: string;
  updated_at: string;
  latest_result: QualityCheckResult | null;
};

export type QualityRuleInput = {
  ds_table: number;
  column: number | null;
  rule_type: QualityRuleType;
  params: QualityRuleParams;
  severity: QualitySeverity;
  is_enabled: boolean;
  description: string;
};

/** Only these may change after creation — a rule never moves to another target. */
export type QualityRuleUpdate = Partial<Pick<QualityRuleInput, "params" | "severity" | "is_enabled" | "description">>;

export type IntegrityColumnRef = QualityColumnRef;

export type IntegrityCheckRow = {
  relation_id: number;
  relation_type: string;
  is_validated: boolean;
  /** The side whose non-null values must exist on `parent`. */
  child: IntegrityColumnRef;
  parent: IntegrityColumnRef;
  /** False for cross-datasource relations (and unsupported source types). */
  checkable: boolean;
  not_checkable_reason: string;
  latest_result: QualityCheckResult | null;
};

export type QualityChecks = {
  rules: QualityRule[];
  relations: IntegrityCheckRow[];
};
