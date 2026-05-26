import type { PermissionGrid } from "@/types/authz";

export type ProjectStatus = "draft" | "active" | "archived";
/** The legacy role codes. Still the label an administrator recognises, but no
 *  longer what authorization branches on — that is `my_permissions`. */
export type ProjectRole = "owner" | "admin" | "architect" | "sql_dev" | "viewer";

export type Project = {
  id: number;
  organization: number;
  name: string;
  description: string;
  owner: { id: number; username: string; email: string; first_name: string; last_name: string };
  status: ProjectStatus;
  my_roles: ProjectRole[];
  /** Resolved server-side; the only thing the UI should gate on. */
  my_permissions: PermissionGrid;
  created_at: string;
  updated_at: string;
};

export type ProjectDashboardStats = {
  datasource_count: number;
  source_table_count: number;
  profiled_table_count: number;
  relation_count: number;
  insight_count: number;
  approved_kpi_count: number;
  final_query_count: number;
  total_tokens: number;
};

export type DashboardTile =
  | "datasources"
  | "source_tables"
  | "profiled_tables"
  | "relations"
  | "insights"
  | "approved_kpis"
  | "final_queries"
  | "tokens";

export type TokenDimension = "task" | "provider" | "user" | "status";

export type DashboardBreakdownItem = { label: string; value: number };

export type DashboardBreakdown = {
  tile: DashboardTile;
  items: DashboardBreakdownItem[];
};

export type ProjectMember = {
  id: number;
  user: { id: number; username: string; email: string; first_name: string; last_name: string };
  role: ProjectRole;
  /** Set when a custom role profile is attached; `role` is then a display label. */
  role_profile: number | null;
  /** What the members table shows — the profile's name, or the legacy role's. */
  role_label: string;
  created_at: string;
};
