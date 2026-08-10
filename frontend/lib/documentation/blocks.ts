// The block palette (spec §3), grouped by domain. `implemented` marks the
// blocks whose collector already renders real content in v1; the rest add fine
// but render a placeholder until their build step lands.

export type BlockScope = "datasource" | "domain";

export type BlockDef = {
  type: string;
  label: string;
  scope?: BlockScope;
  hasBody?: boolean;
  hasLimit?: boolean;
  implemented: boolean;
};

export type BlockGroup = { group: string; blocks: BlockDef[] };

export const BLOCK_CATALOG: BlockGroup[] = [
  {
    group: "Structure",
    blocks: [
      { type: "cover", label: "Cover", implemented: true },
      { type: "toc", label: "Table of contents", implemented: true },
      { type: "rich_text", label: "Rich text", hasBody: true, implemented: true },
      { type: "page_break", label: "Page break", implemented: true },
    ],
  },
  {
    group: "Project & sources",
    blocks: [
      { type: "project_overview", label: "Project overview", implemented: true },
      { type: "datasource_overview", label: "Data sources", scope: "datasource", implemented: true },
    ],
  },
  {
    group: "Catalog",
    blocks: [
      { type: "catalog_summary", label: "Catalog summary", scope: "datasource", implemented: true },
      { type: "catalog_table_list", label: "Table list", scope: "datasource", implemented: true },
      { type: "catalog_table_detail", label: "Table details", scope: "datasource", hasLimit: true, implemented: true },
      { type: "catalog_relations", label: "Relations", scope: "datasource", implemented: true },
      { type: "catalog_erd", label: "ERD diagram", scope: "datasource", implemented: false },
      { type: "data_quality", label: "Data quality", scope: "datasource", implemented: false },
    ],
  },
  {
    group: "KPIs",
    blocks: [
      { type: "kpi_catalog", label: "KPI catalog", scope: "domain", implemented: true },
      { type: "kpi_lineage", label: "KPI lineage", scope: "domain", implemented: false },
      { type: "kpi_source_documents", label: "KPI source documents", scope: "domain", implemented: false },
    ],
  },
  {
    group: "SQL & agents",
    blocks: [
      { type: "sql_queries", label: "SQL queries", implemented: false },
      { type: "agent_workflows", label: "Agent workflows", implemented: false },
    ],
  },
  {
    group: "Cross-cutting",
    blocks: [
      { type: "glossary", label: "Glossary", implemented: true },
      { type: "coverage_report", label: "Coverage report", implemented: true },
      { type: "appendix_raw", label: "Raw appendix", implemented: false },
    ],
  },
];

export const BLOCK_DEFS: Record<string, BlockDef> = Object.fromEntries(
  BLOCK_CATALOG.flatMap((group) => group.blocks).map((block) => [block.type, block])
);

export function blockLabel(type: string): string {
  return BLOCK_DEFS[type]?.label ?? type;
}
