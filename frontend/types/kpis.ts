export type KpiDomain = {
  id: number;
  name: string;
  code: string;
  description: string;
};

export type FileType = "word" | "pdf" | "excel";
export type ExtractionStatus = "pending" | "done" | "failed";
export type KpiStatus = "draft" | "validated" | "rejected";
export type LineageRole = "numerator" | "denominator" | "filter" | "grouping";
export type LineageAggregation = "sum" | "avg" | "count" | "count_distinct" | "min" | "max" | "none";

export type DocResourceSummary = {
  id: number;
  project: number;
  title: string;
  file: string;
  file_type: FileType;
  extraction_status: ExtractionStatus;
  extraction_error: string;
  uploaded_by_username: string;
  uploaded_at: string;
};

export type DocResource = DocResourceSummary & {
  extracted_text: string | null;
};

export type KpiMetricLineage = {
  id: number;
  kpi: number;
  ds_column: number;
  ds_column_name: string;
  role: LineageRole;
  aggregation: LineageAggregation;
  created_at: string;
};

export type ProjectKpiSummary = {
  id: number;
  project: number;
  domain: number;
  domain_name: string;
  name: string;
  formula: string | null;
  granularity: string | null;
  status: KpiStatus;
  doc_resource: number | null;
  duplicate_of: number | null;
  lineage_count: number;
  is_archived: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
};

export type ProjectKpi = {
  id: number;
  project: number;
  domain: number;
  domain_name: string;
  doc_resource: number | null;
  doc_resource_title: string | null;
  name: string;
  description: string;
  formula: string | null;
  granularity: string | null;
  source_excerpt: string;
  status: KpiStatus;
  duplicate_of: number | null;
  duplicate_of_name: string | null;
  lineage: KpiMetricLineage[];
  is_archived: boolean;
  archived_at: string | null;
  created_by: number;
  created_at: string;
  updated_at: string;
};

export type LineageSuggestion = {
  ds_column: number;
  ds_column_name: string;
  role: LineageRole;
  aggregation: LineageAggregation;
};

export type LineageSuggestions = {
  lineage: LineageSuggestion[];
  insufficient_data_reason: string | null;
};
