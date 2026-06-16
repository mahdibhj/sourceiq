export type ConnectionStatus = "untested" | "ok" | "failed";

/** How much of this connection's real data may appear in an LLM prompt.
 * Only the Schema Narrator is affected — every other agent works from names,
 * types and keys at any level. See `DATA_FLOW.md`. */
export type LlmDataExposure = "full" | "no_sample_rows" | "metadata_only";

/** A database reached through a driver, or an HTTP API (REST / OData) —
 * see API_DATASOURCES.md. */
export type DBTypeKind = "sql" | "api";

export type DBType = {
  id: number;
  name: string;
  code: string;
  kind: DBTypeKind;
  driver: string;
  default_port: number;
  is_active: boolean;
};

export type DataSource = {
  id: number;
  project: number;
  db_type: DBType;
  name: string;
  /** The SQL connection fields — blank (port null) for an API datasource,
   * whose connection is `api_connection`. */
  host: string;
  port: number | null;
  database_name: string;
  schema_name: string | null;
  username: string;
  /** Present for an API datasource, null for a database. */
  api_connection: ApiConnection | null;
  connection_status: ConnectionStatus;
  description: string;
  description_source: "generated" | "manual" | "imported" | "";
  ai_description: string;
  last_sync_at: string | null;
  llm_data_exposure: LlmDataExposure;
  /** Whether agents may use documentation insights nobody has reviewed yet
   * (they are labelled UNVERIFIED in the prompt either way). */
  use_unreviewed_insights: boolean;
  /** Assigned known source system (SAP B1…) whose catalogue documentation was
   * imported — see types/originSystems.ts. Set through the dedicated endpoint,
   * never by a plain PATCH. */
  origin_system: number | null;
  origin_system_name: string | null;
  origin_system_has_logo: boolean;
  /** The reference version this datasource imported, vs the reference's version
   * today — differing means a re-import is available. */
  origin_system_version: number | null;
  origin_system_current_version: number | null;
  created_at: string;
  updated_at: string;
};

export type ApiAuthType = "none" | "api_key" | "bearer" | "basic" | "oauth2_client_credentials" | "session_login";

/** How an API datasource is reached (API_DATASOURCES.md). The secret is
 * write-only: the API only ever says whether one is stored. */
export type ApiConnection = {
  base_url: string;
  auth_type: ApiAuthType;
  /** The non-secret half of the authentication: header or parameter name,
   * token_url, client_id, username, login_path… */
  auth_params: Record<string, unknown>;
  has_auth_secret: boolean;
  default_headers: Record<string, string>;
  ca_certificate: string;
  /** Detected by the connection test, never typed in. */
  odata_version: "" | "4" | "2";
  health_path: string;
  created_at: string;
  updated_at: string;
};

export type ApiConnectionInput = {
  base_url: string;
  auth_type: ApiAuthType;
  auth_params: Record<string, unknown>;
  /** Blank on update keeps the stored secret. */
  auth_secret?: string;
  default_headers: Record<string, string>;
  ca_certificate: string;
  health_path?: string;
};

export type PaginationType = "none" | "page" | "offset" | "cursor" | "link_header" | "next_url" | "odata";

export type Pagination = { type: PaginationType } & Record<string, string | number>;

export type EndpointSource = "manual" | "openapi" | "odata_metadata";

/** One resource of an API datasource (API_DATASOURCES.md). */
export type ApiEndpoint = {
  id: number;
  datasource: number;
  name: string;
  group: string;
  path: string;
  query_params: Record<string, string | number | boolean>;
  records_path: string;
  pagination: Pagination;
  primary_key: string[];
  incremental_field: string;
  total_path: string;
  odata_entity_type: string;
  source: EndpointSource;
  is_active: boolean;
  /** The catalogued tables this endpoint produced: its own and its children. */
  tables: { id: number; schema_name: string; table_name: string; json_path: string }[];
  created_at: string;
  updated_at: string;
};

export type ApiEndpointInput = Pick<
  ApiEndpoint,
  "name" | "group" | "path" | "query_params" | "records_path" | "pagination" | "primary_key" | "incremental_field" | "total_path" | "is_active"
>;

/** What discovery proposes — nothing is created until the user keeps it. */
export type EndpointProposal = {
  name: string;
  group: string;
  path: string;
  records_path?: string;
  pagination: Pagination;
  primary_key?: string[];
  odata_entity_type?: string;
  source: EndpointSource;
  summary: string;
  note?: string;
  already_exists: boolean;
};

export type DiscoveryResult = { proposals: EndpointProposal[]; warnings: string[] };

export type TryColumn = {
  name: string;
  data_type: string;
  nullable: boolean;
  is_primary_key: boolean;
  path: string | null;
};

/** "Try" on an unsaved endpoint configuration: real values, shown to the user
 * only — never sent to a model (API_DATASOURCES.md). */
export type TryResult =
  | {
      ok: true;
      records: unknown[];
      raw: string;
      raw_truncated: boolean;
      detected_records_path: string | null;
      tables: { name: string; json_path: string; columns: TryColumn[] }[];
      pagination: { pages_read: number; complete: boolean; hints: string[] };
      stats: { requests: number; records: number; bytes: number; elapsed_ms: number };
    }
  | { ok: false; message: string };
