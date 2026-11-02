import type { DocumentationStatus, RelationType } from "./catalog";
import type { KpiStatus } from "./kpis";

/** `GET /api/v1/projects/{id}/graph/` — the project's Knowledge Graph,
 * assembled from links the catalog already holds. Read-only, catalog-only. */

export type GraphNodeKind = "datasource" | "table" | "kpi" | "query" | "insight";
export type GraphEdgeKind = "contains" | "relation" | "measures" | "reads" | "describes";

type NodeBase = {
  /** "<kind>:<pk>" */
  id: string;
  /** The object's own id, for deep links. */
  ref_id: number;
  label: string;
};

export type GraphDatasourceNode = NodeBase & {
  kind: "datasource";
  datasource_id: number;
  db_type: string;
  source_kind: "sql" | "api";
};

export type GraphTableNode = NodeBase & {
  kind: "table";
  datasource_id: number;
  datasource: string;
  row_count: number | null;
  profiled: boolean;
  column_count: number;
  documentation_status: DocumentationStatus;
};

export type GraphKpiNode = NodeBase & { kind: "kpi"; status: KpiStatus };

export type GraphQueryNode = NodeBase & {
  kind: "query";
  datasource_id: number;
  datasource: string;
  unresolved: string[];
  ambiguous: string[];
};

export type GraphInsightNode = NodeBase & {
  kind: "insight";
  insight_kind: string;
  status: "draft" | "accepted";
  statement: string;
  column: string | null;
  document: string;
  datasource_id: number;
};

export type GraphNode = GraphDatasourceNode | GraphTableNode | GraphKpiNode | GraphQueryNode | GraphInsightNode;

type EdgeBase = { id: string; source: string; target: string };

export type GraphEdge =
  | (EdgeBase & { kind: "contains" | "reads" | "describes" })
  | (EdgeBase & {
      kind: "relation";
      relation_id: number;
      validated: boolean;
      relation_type: RelationType;
      from_column: string;
      to_column: string;
    })
  | (EdgeBase & { kind: "measures"; columns: string[]; roles: string[] });

export type ProjectGraph = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** True when the server dropped nodes past its cap (500). */
  truncated: boolean;
};
