// Documentation Management — API model types (backend snake_case verbatim).

export type DocAudience = "executive" | "technical" | "mixed";
export type DocStatus = "draft" | "built" | "published" | "archived";
export type DocLanguage = "fr" | "en";
export type DocCoverStyle = "minimal" | "gradient" | "image";
export type DocPageFormat = "a4" | "letter";

export type DocTemplateStructureEntry = {
  block_type: string;
  title: string;
  config: Record<string, unknown>;
};

export type DocTemplateListItem = {
  id: number;
  project: number | null;
  name: string;
  code: string;
  description: string;
  audience: DocAudience;
  structure: DocTemplateStructureEntry[];
  section_count: number;
  is_builtin: boolean;
  created_at: string;
  updated_at: string;
};

export type DocThemeListItem = {
  id: number;
  project: number | null;
  name: string;
  code: string;
  primary_color: string;
  accent_color: string;
  text_color: string;
  font_family_headings: string;
  font_family_body: string;
  logo: string | null;
  cover_style: DocCoverStyle;
  page_format: DocPageFormat;
  is_builtin: boolean;
  created_at: string;
};

export type DocumentListItem = {
  id: number;
  project: number;
  title: string;
  subtitle: string;
  audience: DocAudience;
  language: DocLanguage;
  status: DocStatus;
  theme: number;
  theme_name: string;
  template: number | null;
  template_name: string | null;
  current_version: number | null;
  last_built_at: string | null;
  section_count: number;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
};

export type DocSectionItem = {
  id: number;
  document: number;
  parent_section: number | null;
  block_type: string;
  title: string;
  ordinal_position: number;
  config: Record<string, unknown>;
  body_markdown: string;
  is_included: boolean;
  created_at: string;
  updated_at: string;
};

export type DocumentDetail = {
  id: number;
  project: number;
  title: string;
  subtitle: string;
  audience: DocAudience;
  language: DocLanguage;
  status: DocStatus;
  template: number | null;
  template_name: string | null;
  theme: number;
  theme_name: string;
  current_snapshot: number | null;
  current_version: number | null;
  is_archived: boolean;
  archived_at: string | null;
  sections: DocSectionItem[];
  created_by: number | null;
  created_at: string;
  updated_at: string;
};

export type CreateDocumentInput = {
  title: string;
  subtitle?: string;
  template: number;
  theme: number;
  audience: DocAudience;
  language?: DocLanguage;
};

export type UpdateDocumentInput = Partial<{
  title: string;
  subtitle: string;
  audience: DocAudience;
  language: DocLanguage;
  theme: number;
}>;

export type CreateSectionInput = {
  block_type: string;
  title?: string;
  body_markdown?: string;
  config?: Record<string, unknown>;
};

export type UpdateSectionInput = Partial<{
  title: string;
  body_markdown: string;
  is_included: boolean;
  config: Record<string, unknown>;
}>;

export type ScopeOption = { id: number; name: string };

export type DocExportFormat = "pdf" | "html" | "docx" | "md";
export type DocExportStatus = "pending" | "ready" | "failed";

export type DocExportItem = {
  id: number;
  snapshot: number;
  format: DocExportFormat;
  status: DocExportStatus;
  file_size: number | null;
  error_message: string;
  created_at: string;
  completed_at: string | null;
};

export type DocumentationCoverage = {
  score: { tables_documented: number; tables_total: number; percent: number };
  tables: {
    total: number;
    missing_description: string[];
    missing_description_more: number;
    missing_grain: string[];
    missing_grain_more: number;
    missing_business_entity: string[];
    missing_business_entity_more: number;
  };
  columns: { total: number; missing_description: number };
  relations: { total: number; unvalidated: number };
  kpis: { validated_without_lineage: string[] };
};
