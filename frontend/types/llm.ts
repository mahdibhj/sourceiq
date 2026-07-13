export type LLMProvider = "claude" | "chatgpt" | "azure_openai";

export type LLMProviderConfig = {
  id: number;
  project: number;
  provider: LLMProvider;
  has_key: boolean;
  default_model: string;
  azure_endpoint: string;
  azure_deployment: string;
  azure_api_version: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
};

export type LLMCallLogScopeType =
  | "datasource"
  | "table"
  | "column"
  | "document"
  | "kpi"
  | "project"
  | "query_exec"
  | "";

export type LLMCallLog = {
  id: number;
  task_name: string;
  provider: LLMProvider;
  model: string;
  scope_type: LLMCallLogScopeType;
  scope_id: number | null;
  // Resolved server-side from (scope_type, scope_id) against the real target
  // row — null when there's no scope, or the target no longer exists.
  scope_name: string | null;
  scope_url: string | null;
  prompt: string;
  response: string;
  status: "success" | "failure";
  error_message: string;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  duration_ms: number | null;
  triggered_by_username: string | null;
  created_at: string;
};

export type LLMCallLogFilters = {
  task_name?: string;
  provider?: LLMProvider | "";
  status?: "success" | "failure" | "";
  triggered_by?: number | "";
  date_from?: string;
  date_to?: string;
};

export type LLMCallLogFilterOptions = {
  task_names: string[];
  triggered_by: { id: number; username: string }[];
};
