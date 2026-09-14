import type { TableRelation } from "@/types/catalog";

/** A row of `GET /api/v1/projects/{id}/relations/` — the usual
 * `TableRelationSerializer` payload plus the datasource of each side, since
 * the Relationships screen lists relations across every datasource. */
export type ProjectRelation = TableRelation & {
  from_datasource_id: number;
  from_datasource_name: string;
  to_datasource_id: number;
  to_datasource_name: string;
};

export type RelationReviewFilter = "all" | "validated" | "to_review";

export type ProjectRelationFilters = {
  datasourceId?: number | null;
  review?: RelationReviewFilter;
  source?: TableRelation["source"] | null;
};
