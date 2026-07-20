// Datasource documentation (apps.knowledge) — client-provided documentation
// attached to a datasource, analyzed into typed insights that feed the AI
// agents' prompts. See DATASOURCE_KNOWLEDGE.md.

export type UsageTag =
  | "catalog_doc"
  | "relationships"
  | "kpi"
  | "sql_dev"
  | "deliverable"
  | "other";

export type DocInsightKind =
  | "glossary"
  | "business_rule"
  | "join_rule"
  | "grain"
  | "calculation"
  | "constraint"
  | "quality_caveat"
  | "naming_convention"
  | "kpi_definition"
  | "ingestion_rule"
  | "other";

export type DocInsightStatus = "draft" | "accepted" | "rejected";

export type DsDocumentSourceKind = "file" | "url" | "pasted_text";

export type DsDocumentContentType = "pdf" | "word" | "excel" | "image" | "html" | "markdown" | "text";

export type ExtractionStatus = "pending" | "done" | "failed";

export type AnalysisStatus = "pending" | "extracting" | "analyzing" | "analyzed" | "failed";

export type DocInsight = {
  id: number;
  document: number;
  document_title: string;
  section: number | null;
  page_ref: string;
  kind: DocInsightKind;
  statement: string;
  evidence: string;
  usage_tags: UsageTag[];
  ds_table: number | null;
  ds_column: number | null;
  table_name: string;
  column_name: string;
  proposed_target: string;
  confidence: number;
  status: DocInsightStatus;
  reviewed_at: string | null;
  created_at: string;
};

export type DocSection = {
  id: number;
  order: number;
  heading: string;
  page_ref: string;
  text: string;
  char_count: number;
  usage_tags: UsageTag[];
};

export type DsDocumentSummary = {
  id: number;
  title: string;
  source_kind: DsDocumentSourceKind;
  content_type: DsDocumentContentType;
  url: string;
  extraction_status: ExtractionStatus;
  extraction_error: string;
  analysis_status: AnalysisStatus;
  analysis_error: string;
  summary: string;
  usage_tags: UsageTag[];
  language: string;
  insight_count: number;
  pending_insight_count: number;
  created_at: string;
};

export type DsDocument = Omit<DsDocumentSummary, "insight_count" | "pending_insight_count"> & {
  datasource: number;
  file: string | null;
  extracted_text: string;
  sections: DocSection[];
};
