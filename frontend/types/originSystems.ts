/** Origin systems — platform-level catalogue references (SAP B1, Dynamics 365…).
 * Managed by super users, assigned to a datasource by anyone who can manage it.
 * Backend: `apps/origin_systems`. */

export type OriginSystem = {
  id: number;
  name: string;
  slug: string;
  description: string;
  /** Whether a logo exists. Not a URL: backend media is not browser-reachable,
   * so the image is fetched from /api/origin-systems/{id}/logo. */
  has_logo: boolean;
  source_datasource: number | null;
  source_datasource_name: string | null;
  /** Bumped on every capture; a datasource records which version it imported. */
  version: number;
  captured_at: string | null;
  is_active: boolean;
  table_count: number;
  /** How many datasources across the platform use this reference. */
  datasource_count: number;
  created_at: string;
  updated_at: string;
};

export type OriginSystemTable = {
  id: number;
  schema_name: string;
  table_name: string;
  description: string;
  ai_description: string;
  grain: string;
  business_entity: string;
  table_role: string;
  freshness: string;
  is_append_only: boolean;
  column_count: number;
};

/** The dry run and the import result share this shape — the import returns the
 * same report plus what it wrote, so the UI renders one component for both. */
export type OriginSystemMatch = {
  datasource_tables: number;
  reference_tables: number;
  matched_tables: number;
  matched_columns: number;
  datasource_columns: number;
  table_match_percent: number;
  is_low_match: boolean;
  /** Target tables whose name exists in the reference under another schema —
   * the usual cause of a surprisingly low score, named rather than guessed. */
  schema_mismatches: { table: string; reference_schema: string }[];
  schema_mismatch_count: number;
  unmatched_tables: string[];
  unmatched_table_count: number;
  /** Empty unless the match is low; already phrased for display. */
  warning: string;
  tables_written?: number;
  columns_written?: number;
};
